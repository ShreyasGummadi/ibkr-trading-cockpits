"""3-Setup intraday detector, Guarded DTE filter, and defined-risk strategy builder."""

from __future__ import annotations

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from .config import TradingConfig
from .indicators import compute_indicator_snapshot
from .models import (
    Bar,
    CatalystSummary,
    DirectionBias,
    IndicatorSnapshot,
    OptionContractQuote,
    OptionLegSpec,
    SetupType,
    StrategyOrderPlan,
    StrategyType,
)

ET_TZ = ZoneInfo("America/New_York")


def _to_et(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=ET_TZ)
    return dt.astimezone(ET_TZ)


def calc_dte(expiry_yyyymmdd: str, now_et: datetime) -> int:
    exp_date = datetime.strptime(expiry_yyyymmdd, "%Y%m%d").date()
    return (exp_date - _to_et(now_et).date()).days


def select_valid_expirations(
    symbol: str, expirations: list[str], now_et: datetime, cfg: TradingConfig
) -> list[tuple[str, int]]:
    """Apply Guarded DTE policy:
    - SPY/QQQ: 1-4 DTE always; 0 DTE allowed strictly before 13:00 ET.
    - Single stocks: strictly 5-14 DTE; 0 DTE permanently banned.
    """
    ref = _to_et(now_et)
    sym = symbol.upper()
    is_index = sym in {s.upper() for s in cfg.dte.index_symbols}
    cutoff_0dte = cfg.dte.allow_index_0dte_before_et.split(":")
    cutoff_time = time(int(cutoff_0dte[0]), int(cutoff_0dte[1]))

    valid: list[tuple[str, int]] = []
    for exp in sorted(set(expirations)):
        try:
            dte = calc_dte(exp, ref)
        except ValueError:
            continue
        if is_index:
            if dte == 0:
                if ref.time() < cutoff_time:
                    valid.append((exp, dte))
            elif cfg.dte.index_min_dte <= dte <= cfg.dte.index_max_dte:
                valid.append((exp, dte))
        else:
            # Never allow 0DTE or < stock_min_dte on single-name stocks
            if dte <= 0:
                continue
            if cfg.dte.stock_min_dte <= dte <= cfg.dte.stock_max_dte:
                valid.append((exp, dte))

    # Prefer 1+ DTE first for indices unless 0DTE is the only/best liquid early-session match
    valid.sort(key=lambda item: (item[1] == 0, item[1]))
    return valid


def _quote_to_leg(q: OptionContractQuote, action: str) -> OptionLegSpec:
    return OptionLegSpec(
        con_id=q.con_id,
        symbol=q.symbol,
        expiry=q.expiry,
        strike=q.strike,
        right=q.right,
        action=action,
        ratio=1,
        bid=q.bid,
        ask=q.ask,
        mid=q.mid,
        delta=q.delta,
        implied_vol=q.implied_vol,
        open_interest=q.open_interest,
        volume=q.volume,
        multiplier=q.multiplier,
        exchange=q.exchange,
    )


def _pick_by_delta(
    quotes: list[OptionContractQuote],
    right: str,
    target_abs_delta: float,
    expiry: str,
) -> OptionContractQuote | None:
    pool = [
        q
        for q in quotes
        if q.expiry == expiry and q.right == right and q.mid > 0 and abs(q.delta) > 0
    ]
    if not pool:
        return None
    return min(pool, key=lambda q: abs(abs(q.delta) - target_abs_delta))


def _combo_spread_pct(legs: list[OptionLegSpec], net_mid: float) -> float:
    denom = max(abs(net_mid), 0.10)
    total_width = sum(max(0.0, l.ask - l.bid) for l in legs if l.bid > 0 and l.ask >= l.bid)
    return round((total_width / denom) * 100.0, 2)


class StrategyEngine:
    """Evaluates the 3-Setup Playbook and constructs defined-risk StrategyOrderPlans."""

    def __init__(self, cfg: TradingConfig) -> None:
        self.cfg = cfg

    def detect_setup(
        self,
        snap: IndicatorSnapshot,
        catalyst: CatalystSummary,
        iv_rank: float,
        now_et: datetime,
    ) -> tuple[SetupType, DirectionBias, str] | None:
        ref = _to_et(now_et)
        t = ref.time()
        entry_start = self.cfg.session.time_of("entry_start_time")
        entry_cutoff = self.cfg.session.time_of("entry_cutoff_time")
        if not (entry_start <= t <= entry_cutoff):
            return None

        sym = snap.symbol.upper()
        is_index = sym in {s.upper() for s in self.cfg.dte.index_symbols}

        # Setup 1: News + 5m/15m ORB Breakout
        orb_high = max(snap.orb5_high, snap.orb15_high)
        orb_low = min(snap.orb5_low, snap.orb15_low)
        if snap.rvol >= self.cfg.watchlist.min_rvol:
            if (
                snap.last_price > orb_high
                and snap.last_price > snap.vwap
                and snap.ema9 > snap.ema21
                and catalyst.bias != DirectionBias.BEARISH
            ):
                return (
                    SetupType.NEWS_ORB_BREAKOUT,
                    DirectionBias.BULLISH,
                    f"ORB breakout above {orb_high:.2f} & VWAP {snap.vwap:.2f} (RVOL {snap.rvol:.2f}x, Catalyst {catalyst.score:.1f})",
                )
            if (
                snap.last_price < orb_low
                and snap.last_price < snap.vwap
                and snap.ema9 < snap.ema21
                and catalyst.bias != DirectionBias.BULLISH
            ):
                return (
                    SetupType.NEWS_ORB_BREAKOUT,
                    DirectionBias.BEARISH,
                    f"ORB breakdown below {orb_low:.2f} & VWAP {snap.vwap:.2f} (RVOL {snap.rvol:.2f}x, Catalyst {catalyst.score:.1f})",
                )

        # Setup 2: Trend Pullback to VWAP / 9-EMA
        pullback_tol = max(0.05, snap.atr14 * self.cfg.strategies.pullback_atr_mult)
        if snap.adx14 >= self.cfg.strategies.trend_min_adx:
            near_bull_support = (
                abs(snap.last_price - snap.vwap) <= pullback_tol
                or abs(snap.last_price - snap.ema9) <= pullback_tol
            )
            if near_bull_support and snap.ema9 > snap.ema21 and snap.last_price >= snap.ema21 and snap.rsi14 < 70:
                return (
                    SetupType.VWAP_EMA_PULLBACK,
                    DirectionBias.BULLISH,
                    f"Uptrend pullback to VWAP/EMA9 (ADX {snap.adx14:.1f}, ATR tol {pullback_tol:.2f})",
                )
            if near_bull_support and snap.ema9 < snap.ema21 and snap.last_price <= snap.ema21 and snap.rsi14 > 30:
                return (
                    SetupType.VWAP_EMA_PULLBACK,
                    DirectionBias.BEARISH,
                    f"Downtrend pullback to VWAP/EMA9 (ADX {snap.adx14:.1f}, ATR tol {pullback_tol:.2f})",
                )

        # Setup 3: Post-10:30 AM SPY/QQQ Range / High-IV Premium Selling
        range_start = self.cfg.session.time_of("index_range_start_time")
        range_cutoff = self.cfg.session.time_of("index_range_cutoff_time")
        if (
            is_index
            and range_start <= t <= range_cutoff
            and snap.adx14 < self.cfg.strategies.index_range_max_adx
            and iv_rank >= self.cfg.strategies.index_range_min_iv_rank
        ):
            if 40.0 <= snap.rsi14 <= 60.0:
                return (
                    SetupType.INDEX_RANGE_HIGH_IV,
                    DirectionBias.NEUTRAL,
                    f"{sym} range-bound high-IV regime (ADX {snap.adx14:.1f}, IVR {iv_rank:.1f}%, RSI {snap.rsi14:.1f})",
                )
            if snap.rsi14 < 40.0 and snap.last_price <= snap.vwap:
                return (
                    SetupType.INDEX_RANGE_HIGH_IV,
                    DirectionBias.BULLISH,
                    f"{sym} oversold range support high-IV (ADX {snap.adx14:.1f}, IVR {iv_rank:.1f}%)",
                )
            if snap.rsi14 > 60.0 and snap.last_price >= snap.vwap:
                return (
                    SetupType.INDEX_RANGE_HIGH_IV,
                    DirectionBias.BEARISH,
                    f"{sym} overbought range resistance high-IV (ADX {snap.adx14:.1f}, IVR {iv_rank:.1f}%)",
                )

        return None

    def build_plan(
        self,
        symbol: str,
        bars: list[Bar],
        quotes: list[OptionContractQuote],
        iv_rank: float,
        catalyst: CatalystSummary,
        now_et: datetime | None = None,
    ) -> StrategyOrderPlan | None:
        ref = _to_et(now_et or datetime.now(ET_TZ))
        snap = compute_indicator_snapshot(symbol, bars)
        detected = self.detect_setup(snap, catalyst, iv_rank, ref)
        if not detected:
            return None

        setup_type, bias, rationale = detected
        expirations = [q.expiry for q in quotes]
        valid_exps = select_valid_expirations(symbol, expirations, ref, self.cfg)
        if not valid_exps:
            return None
        expiry, dte = valid_exps[0]

        if setup_type == SetupType.INDEX_RANGE_HIGH_IV:
            # Guard: Credit spreads & Iron Condors restricted strictly to SPY/QQQ
            if symbol.upper() not in {s.upper() for s in self.cfg.dte.index_symbols}:
                return None
            if bias == DirectionBias.NEUTRAL:
                return self._build_iron_condor(
                    symbol, snap.last_price, quotes, expiry, dte, iv_rank, rationale, ref
                )
            return self._build_credit_vertical(
                symbol, snap.last_price, bias, quotes, expiry, dte, iv_rank, rationale, ref
            )

        # Directional Setup 1 or Setup 2
        if iv_rank >= self.cfg.strategies.high_iv_rank_threshold:
            return self._build_debit_vertical(
                symbol, snap.last_price, setup_type, bias, quotes, expiry, dte, iv_rank, rationale, ref
            )
        single = self._build_single_leg(
            symbol, snap.last_price, setup_type, bias, quotes, expiry, dte, iv_rank, rationale, ref
        )
        if single and single.max_loss_per_contract_usd > self.cfg.risk.max_risk_usd_per_trade:
            spread = self._build_debit_vertical(
                symbol,
                snap.last_price,
                setup_type,
                bias,
                quotes,
                expiry,
                dte,
                iv_rank,
                f"{rationale} | Premium > ${self.cfg.risk.max_risk_usd_per_trade:.0f} cap -> Debit Spread",
                ref,
            )
            if spread:
                return spread
        return single

    def _build_single_leg(
        self,
        symbol: str,
        spot: float,
        setup_type: SetupType,
        bias: DirectionBias,
        quotes: list[OptionContractQuote],
        expiry: str,
        dte: int,
        iv_rank: float,
        rationale: str,
        now_et: datetime,
    ) -> StrategyOrderPlan | None:
        right = "C" if bias == DirectionBias.BULLISH else "P"
        strategy = StrategyType.LONG_CALL if right == "C" else StrategyType.LONG_PUT
        target_delta = (
            self.cfg.strategies.long_option_delta_min + self.cfg.strategies.long_option_delta_max
        ) / 2.0
        q = _pick_by_delta(quotes, right, target_delta, expiry)
        if not q or q.mid <= 0:
            return None

        entry = round(q.mid, 2)
        stop = round(entry * (1.0 - self.cfg.exits.long_stop_loss_pct), 2)
        tp = round(entry * (1.0 + self.cfg.exits.long_trail_activation_pct * 1.5), 2)
        leg = _quote_to_leg(q, "BUY")
        max_loss_usd = round(entry * q.multiplier, 2)
        max_profit_usd = round(entry * 2.0 * q.multiplier, 2)

        return StrategyOrderPlan(
            symbol=symbol.upper(),
            setup_type=setup_type,
            strategy_type=strategy,
            direction=bias,
            expiry=expiry,
            dte=dte,
            legs=[leg],
            entry_limit_price=entry,
            is_credit=False,
            max_loss_per_contract_usd=max_loss_usd,
            max_profit_per_contract_usd=max_profit_usd,
            stop_loss_price=max(0.01, stop),
            take_profit_price=tp,
            iv_rank=iv_rank,
            underlying_price=spot,
            rationale=rationale,
            created_at=now_et,
            combo_spread_pct=q.spread_pct,
        )

    def _build_debit_vertical(
        self,
        symbol: str,
        spot: float,
        setup_type: SetupType,
        bias: DirectionBias,
        quotes: list[OptionContractQuote],
        expiry: str,
        dte: int,
        iv_rank: float,
        rationale: str,
        now_et: datetime,
    ) -> StrategyOrderPlan | None:
        right = "C" if bias == DirectionBias.BULLISH else "P"
        strategy = (
            StrategyType.BULL_CALL_DEBIT_SPREAD
            if right == "C"
            else StrategyType.BEAR_PUT_DEBIT_SPREAD
        )
        long_q = _pick_by_delta(quotes, right, self.cfg.strategies.debit_spread_long_delta, expiry)
        if not long_q:
            return None

        short_candidates = [
            q
            for q in quotes
            if q.expiry == expiry
            and q.right == right
            and q.mid > 0
            and ((right == "C" and q.strike > long_q.strike) or (right == "P" and q.strike < long_q.strike))
        ]
        if not short_candidates:
            return self._build_single_leg(
                symbol, spot, setup_type, bias, quotes, expiry, dte, iv_rank, rationale, now_et
            )
        short_q = min(
            short_candidates,
            key=lambda q: abs(abs(q.delta) - self.cfg.strategies.debit_spread_short_delta),
        )
        net_debit = round(long_q.mid - short_q.mid, 2)
        width = abs(short_q.strike - long_q.strike)
        if net_debit <= 0.05 or width <= net_debit:
            return None

        legs = [_quote_to_leg(long_q, "BUY"), _quote_to_leg(short_q, "SELL")]
        max_loss_usd = round(net_debit * 100.0, 2)
        max_profit_usd = round((width - net_debit) * 100.0, 2)
        stop = round(net_debit * (1.0 - self.cfg.exits.debit_spread_stop_loss_pct), 2)
        tp = round(
            net_debit + (width - net_debit) * self.cfg.exits.debit_spread_take_profit_max_pct, 2
        )

        return StrategyOrderPlan(
            symbol=symbol.upper(),
            setup_type=setup_type,
            strategy_type=strategy,
            direction=bias,
            expiry=expiry,
            dte=dte,
            legs=legs,
            entry_limit_price=net_debit,
            is_credit=False,
            max_loss_per_contract_usd=max_loss_usd,
            max_profit_per_contract_usd=max_profit_usd,
            stop_loss_price=max(0.01, stop),
            take_profit_price=tp,
            iv_rank=iv_rank,
            underlying_price=spot,
            rationale=f"{rationale} | High IVR ({iv_rank:.1f}%) -> Debit Spread",
            created_at=now_et,
            combo_spread_pct=_combo_spread_pct(legs, net_debit),
        )

    def _build_credit_vertical(
        self,
        symbol: str,
        spot: float,
        bias: DirectionBias,
        quotes: list[OptionContractQuote],
        expiry: str,
        dte: int,
        iv_rank: float,
        rationale: str,
        now_et: datetime,
    ) -> StrategyOrderPlan | None:
        # Bullish bias sells Bull Put Credit Spread; Bearish sells Bear Call Credit Spread
        right = "P" if bias == DirectionBias.BULLISH else "C"
        strategy = (
            StrategyType.BULL_PUT_CREDIT_SPREAD
            if bias == DirectionBias.BULLISH
            else StrategyType.BEAR_CALL_CREDIT_SPREAD
        )
        short_q = _pick_by_delta(quotes, right, self.cfg.strategies.credit_spread_short_delta, expiry)
        if not short_q:
            return None

        wing_target = (
            short_q.strike - self.cfg.strategies.credit_spread_wing_width_spy_qqq
            if right == "P"
            else short_q.strike + self.cfg.strategies.credit_spread_wing_width_spy_qqq
        )
        long_candidates = [
            q
            for q in quotes
            if q.expiry == expiry
            and q.right == right
            and q.mid > 0
            and ((right == "P" and q.strike < short_q.strike) or (right == "C" and q.strike > short_q.strike))
        ]
        if not long_candidates:
            return None
        long_q = min(long_candidates, key=lambda q: abs(q.strike - wing_target))

        net_credit = round(short_q.mid - long_q.mid, 2)
        width = abs(short_q.strike - long_q.strike)
        if net_credit <= 0.15 or width <= net_credit:
            return None

        legs = [_quote_to_leg(short_q, "SELL"), _quote_to_leg(long_q, "BUY")]
        max_loss_usd = round((width - net_credit) * 100.0, 2)
        max_profit_usd = round(net_credit * 100.0, 2)
        # IBKR BAG BUY convention: negative limit price = net credit received
        entry_limit = -net_credit
        tp_debit = round(net_credit * (1.0 - self.cfg.exits.credit_take_profit_pct), 2)
        sl_debit = round(net_credit * self.cfg.exits.credit_stop_loss_credit_mult, 2)

        return StrategyOrderPlan(
            symbol=symbol.upper(),
            setup_type=SetupType.INDEX_RANGE_HIGH_IV,
            strategy_type=strategy,
            direction=bias,
            expiry=expiry,
            dte=dte,
            legs=legs,
            entry_limit_price=entry_limit,
            is_credit=True,
            max_loss_per_contract_usd=max_loss_usd,
            max_profit_per_contract_usd=max_profit_usd,
            stop_loss_price=sl_debit,
            take_profit_price=max(0.01, tp_debit),
            iv_rank=iv_rank,
            underlying_price=spot,
            rationale=rationale,
            created_at=now_et,
            combo_spread_pct=_combo_spread_pct(legs, net_credit),
        )

    def _build_iron_condor(
        self,
        symbol: str,
        spot: float,
        quotes: list[OptionContractQuote],
        expiry: str,
        dte: int,
        iv_rank: float,
        rationale: str,
        now_et: datetime,
    ) -> StrategyOrderPlan | None:
        short_put = _pick_by_delta(quotes, "P", self.cfg.strategies.iron_condor_short_delta, expiry)
        short_call = _pick_by_delta(quotes, "C", self.cfg.strategies.iron_condor_short_delta, expiry)
        if not short_put or not short_call or short_put.strike >= short_call.strike:
            return None

        w = self.cfg.strategies.iron_condor_wing_width_spy_qqq
        long_puts = [
            q for q in quotes if q.expiry == expiry and q.right == "P" and q.mid > 0 and q.strike < short_put.strike
        ]
        long_calls = [
            q for q in quotes if q.expiry == expiry and q.right == "C" and q.mid > 0 and q.strike > short_call.strike
        ]
        if not long_puts or not long_calls:
            return None
        long_put = min(long_puts, key=lambda q: abs(q.strike - (short_put.strike - w)))
        long_call = min(long_calls, key=lambda q: abs(q.strike - (short_call.strike + w)))

        net_credit = round((short_put.mid - long_put.mid) + (short_call.mid - long_call.mid), 2)
        max_wing = max(abs(short_put.strike - long_put.strike), abs(long_call.strike - short_call.strike))
        if net_credit <= 0.25 or max_wing <= net_credit:
            return None

        legs = [
            _quote_to_leg(short_put, "SELL"),
            _quote_to_leg(long_put, "BUY"),
            _quote_to_leg(short_call, "SELL"),
            _quote_to_leg(long_call, "BUY"),
        ]
        max_loss_usd = round((max_wing - net_credit) * 100.0, 2)
        max_profit_usd = round(net_credit * 100.0, 2)
        tp_debit = round(net_credit * (1.0 - self.cfg.exits.credit_take_profit_pct), 2)
        sl_debit = round(net_credit * self.cfg.exits.credit_stop_loss_credit_mult, 2)

        return StrategyOrderPlan(
            symbol=symbol.upper(),
            setup_type=SetupType.INDEX_RANGE_HIGH_IV,
            strategy_type=StrategyType.IRON_CONDOR,
            direction=DirectionBias.NEUTRAL,
            expiry=expiry,
            dte=dte,
            legs=legs,
            entry_limit_price=-net_credit,
            is_credit=True,
            max_loss_per_contract_usd=max_loss_usd,
            max_profit_per_contract_usd=max_profit_usd,
            stop_loss_price=sl_debit,
            take_profit_price=max(0.01, tp_debit),
            iv_rank=iv_rank,
            underlying_price=spot,
            rationale=rationale,
            created_at=now_et,
            combo_spread_pct=_combo_spread_pct(legs, net_credit),
        )


def offline_demo_inputs(
    symbol: str = "SPY", now_et: datetime | None = None
) -> tuple[list[Bar], list[OptionContractQuote], float, CatalystSummary, datetime]:
    """Generate deterministic bars, option chain quotes, and catalyst for offline testing."""
    ref = _to_et(now_et or datetime.now(ET_TZ).replace(hour=10, minute=45, second=0, microsecond=0))
    sym = symbol.upper()
    base = 600.0 if sym == "SPY" else (520.0 if sym == "QQQ" else 140.0)
    exp = (ref.date() + timedelta(days=2 if sym in {"SPY", "QQQ"} else 7)).strftime("%Y%m%d")

    bars: list[Bar] = []
    start = datetime.combine(ref.date(), time(9, 30), tzinfo=ET_TZ)
    price = base
    for i in range(16):
        ts = start + timedelta(minutes=5 * i)
        if i < 3:
            # Opening range
            o, h, l, c, v = price, price + 0.45, price - 0.35, price + 0.15, 100000.0
        else:
            # Steady breakout above ORB + VWAP with elevated RVOL on final bar
            step = 0.32 if i < 15 else 0.75
            o = price
            c = price + step
            h = c + 0.20
            l = o - 0.10
            v = 110000.0 if i < 15 else 240000.0
        bars.append(Bar(timestamp=ts, open=round(o, 2), high=round(h, 2), low=round(l, 2), close=round(c, 2), volume=v))
        price = c

    spot = bars[-1].close
    quotes: list[OptionContractQuote] = []
    for idx, offset in enumerate([-6.0, -3.0, 0.0, 2.0, 4.0, 6.0]):
        k = round(spot + offset, 0)
        call_delta = max(0.08, min(0.85, 0.52 - offset * 0.06))
        put_delta = -max(0.08, min(0.85, 0.48 + offset * 0.06))
        call_mid = max(0.35, round(max(0.4, spot - k + 2.2), 2))
        put_mid = max(0.35, round(max(0.4, k - spot + 2.1), 2))
        quotes.append(
            OptionContractQuote(
                symbol=sym,
                con_id=900000 + idx * 2,
                expiry=exp,
                strike=k,
                right="C",
                bid=round(call_mid - 0.02, 2),
                ask=round(call_mid + 0.02, 2),
                last=call_mid,
                delta=call_delta,
                gamma=0.05,
                theta=-0.12,
                vega=0.14,
                implied_vol=0.22,
                open_interest=12000,
                volume=4500,
            )
        )
        quotes.append(
            OptionContractQuote(
                symbol=sym,
                con_id=900001 + idx * 2,
                expiry=exp,
                strike=k,
                right="P",
                bid=round(put_mid - 0.02, 2),
                ask=round(put_mid + 0.02, 2),
                last=put_mid,
                delta=put_delta,
                gamma=0.05,
                theta=-0.12,
                vega=0.14,
                implied_vol=0.23,
                open_interest=11500,
                volume=4100,
            )
        )

    cat = CatalystSummary(
        symbol=sym,
        score=7.5,
        bias=DirectionBias.BULLISH,
        top_headline=f"{sym} breaks above opening range on strong institutional flow",
        event_count=2,
    )
    return bars, quotes, 38.0, cat, ref
