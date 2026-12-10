"""3-setup 1m/5m strategy engine with optional 15m MTF filter and live Signal Anatomy checklists."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from .config import StrategyConfig
from .indicators import compute_snapshot, round_to_tick
from .models import (
    SETUP_PULLBACK,
    SETUP_RANGE,
    SETUP_SQUEEZE,
    Bar,
    IndicatorSnapshot,
    InstrumentSpec,
    Signal,
    SignalAnatomy,
    SignalCondition,
)


@dataclass(slots=True)
class StrategySettings:
    bar_size: str = "5m"
    mtf_filter: bool = True
    modes: dict[str, str] = field(default_factory=lambda: {SETUP_SQUEEZE: "AUTO", SETUP_PULLBACK: "AUTO", SETUP_RANGE: "AUTO"})
    donchian_len: int = 20
    rvol_min: float = 1.5
    adx_trend_min: float = 22.0
    adx_range_max: float = 20.0
    rsi_low: float = 25.0
    rsi_high: float = 75.0
    pullback_atr: float = 0.35
    atr_stop_mult: float = 1.2
    reward_r: float = 2.0

    @staticmethod
    def from_config(sc: StrategyConfig, mtf_filter: bool) -> "StrategySettings":
        return StrategySettings(
            bar_size=sc.bar_size,
            mtf_filter=mtf_filter,
            modes={SETUP_SQUEEZE: sc.squeeze_breakout_mode.upper(), SETUP_PULLBACK: sc.trend_pullback_mode.upper(), SETUP_RANGE: sc.range_reversion_mode.upper()},
            donchian_len=sc.donchian_len, rvol_min=sc.rvol_min, adx_trend_min=sc.adx_trend_min,
            adx_range_max=sc.adx_range_max, rsi_low=sc.rsi_low, rsi_high=sc.rsi_high,
            pullback_atr=sc.pullback_atr, atr_stop_mult=sc.atr_stop_mult, reward_r=sc.reward_r,
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def update(self, data: dict[str, Any]) -> None:
        numeric = {"donchian_len": int, "rvol_min": float, "adx_trend_min": float, "adx_range_max": float, "rsi_low": float, "rsi_high": float, "pullback_atr": float, "atr_stop_mult": float, "reward_r": float}
        for k, caster in numeric.items():
            if k in data and data[k] is not None:
                setattr(self, k, caster(data[k]))
        if data.get("bar_size") in ("1m", "5m"):
            self.bar_size = data["bar_size"]
        if "mtf_filter" in data:
            self.mtf_filter = bool(data["mtf_filter"])
        for setup, mode in (data.get("modes") or {}).items():
            if setup in self.modes and str(mode).upper() in ("AUTO", "SIGNAL_ONLY", "OFF"):
                self.modes[setup] = str(mode).upper()
        # sanity clamps
        self.donchian_len = max(5, min(self.donchian_len, 100))
        self.atr_stop_mult = max(0.3, min(self.atr_stop_mult, 5.0))
        self.reward_r = max(0.5, min(self.reward_r, 6.0))


@dataclass(slots=True)
class EvaluationResult:
    symbol: str
    snapshot: IndicatorSnapshot
    anatomies: list[SignalAnatomy]
    signals: list[Signal]

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "snapshot": self.snapshot.to_dict(),
            "anatomies": [a.to_dict() for a in self.anatomies],
            "signals": [s.to_dict() for s in self.signals],
        }


def _fmt(x: float, nd: int = 2) -> str:
    return f"{x:,.{nd}f}"


def _price_nd(spec: InstrumentSpec) -> int:
    t = spec.min_tick
    return 2 if t >= 0.01 else (4 if t >= 0.0001 else 6)


class WeekendStrategyEngine:
    MIN_BARS = 45

    def evaluate(self, symbol: str, bars: list[Bar], spec: InstrumentSpec, settings: StrategySettings) -> EvaluationResult:
        snap = compute_snapshot(bars, spec.asset_class, settings.donchian_len)
        if len(bars) < self.MIN_BARS:
            return EvaluationResult(symbol, snap, [], [])
        nd = _price_nd(spec)
        anatomies = [
            self._squeeze(symbol, bars, snap, settings, nd),
            self._pullback(symbol, bars, snap, settings, nd),
            self._range(symbol, bars, snap, settings, nd),
        ]
        signals: list[Signal] = []
        for a in anatomies:
            if a.mode != "OFF" and a.triggered:
                signals.append(self._build_signal(symbol, bars, snap, spec, settings, a))
        return EvaluationResult(symbol, snap, anatomies, signals)

    def _mtf_cond(self, direction: str, snap: IndicatorSnapshot, settings: StrategySettings) -> SignalCondition:
        if not settings.mtf_filter:
            return SignalCondition("15m trend filter", True, f"{snap.mtf_bias} (filter off)", "off")
        return SignalCondition("15m trend aligned", snap.mtf_bias == direction, snap.mtf_bias, direction)

    def _squeeze(self, symbol: str, bars: list[Bar], s: IndicatorSnapshot, st: StrategySettings, nd: int) -> SignalAnatomy:
        mid = (s.donchian_high + s.donchian_low) / 2.0
        direction = "LONG" if s.last >= mid else "SHORT"
        brk = s.last > s.donchian_high if direction == "LONG" else s.last < s.donchian_low
        level = s.donchian_high if direction == "LONG" else s.donchian_low
        expanding = s.bb_width > s.bb_width_prev * 1.10 and s.bb_width > 0
        ext_atr = abs(s.last - s.ema21) / s.atr14 if s.atr14 > 0 else 0.0
        not_extended = ext_atr <= 3.0
        conds = [
            SignalCondition(f"Close {'>' if direction == 'LONG' else '<'} {st.donchian_len}-bar Donchian", brk, _fmt(s.last, nd), _fmt(level, nd)),
            SignalCondition("Squeeze (BB inside Keltner) in last 12 bars", s.squeeze_recent, "yes" if s.squeeze_recent else "no", "yes"),
            SignalCondition("Bollinger width expanding >10%", expanding, f"{s.bb_width * 100:.3f}%", f"> {s.bb_width_prev * 110:.3f}%"),
            SignalCondition(f"RVOL >= {st.rvol_min:.1f}x", s.rvol >= st.rvol_min, f"{s.rvol:.2f}x", f"{st.rvol_min:.1f}x"),
            SignalCondition("Breakout not over-extended (<=3.0 ATR from EMA21)", not_extended, f"{ext_atr:.2f} ATR", "<= 3.00 ATR"),
            self._mtf_cond(direction, s, st),
        ]
        return SignalAnatomy(SETUP_SQUEEZE, symbol, direction, st.modes[SETUP_SQUEEZE], conds)

    def _pullback(self, symbol: str, bars: list[Bar], s: IndicatorSnapshot, st: StrategySettings, nd: int) -> SignalAnatomy:
        direction = "LONG" if s.ema9 >= s.ema21 else "SHORT"
        pullback_bars = bars[-3:-1]
        tol = st.pullback_atr * s.atr14
        if direction == "LONG":
            trend_ok = s.ema9 > s.ema21 and s.last > s.vwap
            dist = min(min(abs(b.low - s.vwap), abs(b.low - s.ema21)) for b in pullback_bars)
            touched = any(b.low <= max(s.vwap, s.ema21) + tol for b in pullback_bars)
            confirm = bars[-1].close > bars[-1].open and bars[-1].close > s.ema9
        else:
            trend_ok = s.ema9 < s.ema21 and s.last < s.vwap
            dist = min(min(abs(b.high - s.vwap), abs(b.high - s.ema21)) for b in pullback_bars)
            touched = any(b.high >= min(s.vwap, s.ema21) - tol for b in pullback_bars)
            confirm = bars[-1].close < bars[-1].open and bars[-1].close < s.ema9

        anchor_dist_atr = min(abs(s.last - s.ema21), abs(s.last - s.vwap)) / s.atr14 if s.atr14 > 0 else 0.0
        body_atr = abs(bars[-1].close - bars[-1].open) / s.atr14 if s.atr14 > 0 else 0.0
        rsi_ok = (s.rsi14 <= 66.0) if direction == "LONG" else (s.rsi14 >= 34.0)
        vol_ok = s.rvol >= 0.70
        no_chase = (anchor_dist_atr <= 1.25) and (body_atr <= 1.8) and rsi_ok and vol_ok

        conds = [
            SignalCondition(f"ADX >= {st.adx_trend_min:.0f}", s.adx14 >= st.adx_trend_min, f"{s.adx14:.1f}", f"{st.adx_trend_min:.0f}"),
            SignalCondition(f"EMA9 {'>' if direction == 'LONG' else '<'} EMA21 & price vs VWAP", trend_ok, f"{_fmt(s.ema9, nd)} / {_fmt(s.ema21, nd)}", direction),
            SignalCondition(f"Pullback within {st.pullback_atr:.2f} ATR of VWAP/EMA21", touched, f"{_fmt(dist, nd)}", f"<= {_fmt(tol, nd)}"),
            SignalCondition("Confirmation candle closes beyond EMA9", confirm, _fmt(bars[-1].close, nd), _fmt(s.ema9, nd)),
            SignalCondition("No chase (<=1.25 ATR, RSI 34-66, RVOL>=0.7x)", no_chase, f"{anchor_dist_atr:.2f} ATR · RSI {s.rsi14:.0f} · {s.rvol:.2f}x", "<=1.25 ATR"),
            self._mtf_cond(direction, s, st),
        ]
        return SignalAnatomy(SETUP_PULLBACK, symbol, direction, st.modes[SETUP_PULLBACK], conds)

    def _range(self, symbol: str, bars: list[Bar], s: IndicatorSnapshot, st: StrategySettings, nd: int) -> SignalAnatomy:
        direction = "LONG" if s.rsi14 < 50 else "SHORT"
        lower2 = min(s.bb_lower, s.vwap - 2 * s.vwap_sd) if s.vwap_sd > 0 else s.bb_lower
        upper2 = max(s.bb_upper, s.vwap + 2 * s.vwap_sd) if s.vwap_sd > 0 else s.bb_upper
        low_band = max(s.bb_lower, s.vwap - 2 * s.vwap_sd) if s.vwap_sd > 0 else s.bb_lower
        high_band = min(s.bb_upper, s.vwap + 2 * s.vwap_sd) if s.vwap_sd > 0 else s.bb_upper
        if direction == "LONG":
            rsi_ok = s.rsi14 <= st.rsi_low
            band_ok = bars[-1].low <= low_band
            band_txt = (_fmt(bars[-1].low, nd), f"<= {_fmt(low_band, nd)}")
        else:
            rsi_ok = s.rsi14 >= st.rsi_high
            band_ok = bars[-1].high >= high_band
            band_txt = (_fmt(bars[-1].high, nd), f">= {_fmt(high_band, nd)}")
        _ = (lower2, upper2)
        conds = [
            SignalCondition(f"ADX < {st.adx_range_max:.0f} (ranging)", s.adx14 < st.adx_range_max, f"{s.adx14:.1f}", f"< {st.adx_range_max:.0f}"),
            SignalCondition(f"RSI {'<=' if direction == 'LONG' else '>='} {st.rsi_low if direction == 'LONG' else st.rsi_high:.0f}", rsi_ok, f"{s.rsi14:.1f}", f"{st.rsi_low if direction == 'LONG' else st.rsi_high:.0f}"),
            SignalCondition("Tagged 2σ band (Bollinger / VWAP)", band_ok, band_txt[0], band_txt[1]),
        ]
        return SignalAnatomy(SETUP_RANGE, symbol, direction, st.modes[SETUP_RANGE], conds)

    def _build_signal(self, symbol: str, bars: list[Bar], s: IndicatorSnapshot, spec: InstrumentSpec, st: StrategySettings, a: SignalAnatomy) -> Signal:
        entry = bars[-1].close
        atr = s.atr14 if s.atr14 > 0 else max(entry * 0.002, spec.min_tick * 4)
        risk = max(atr * st.atr_stop_mult, spec.min_tick * 4)
        sign = 1 if a.direction == "LONG" else -1
        stop = entry - sign * risk
        target = entry + sign * risk * st.reward_r
        if a.setup == SETUP_RANGE and s.bb_mid > 0:
            mid_target = s.bb_mid
            if sign * (mid_target - entry) >= risk * 1.0:
                target = mid_target
        stop = round_to_tick(stop, spec.min_tick)
        target = round_to_tick(target, spec.min_tick)
        passed = ", ".join(c.name for c in a.conditions)
        rationale = f"{a.direction} {a.setup.replace('_', ' ').title()} on {symbol}: {passed}. ATR {atr:.4g}, 15m bias {s.mtf_bias}."
        return Signal(symbol, a.setup, a.direction, entry, stop, target, int(bars[-1].ts.timestamp()), rationale, a, s)
