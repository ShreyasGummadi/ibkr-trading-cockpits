"""Interactive Futures Practice Tape: replay real IBKR 5m Globex bars bar-by-bar while CME is closed."""

from __future__ import annotations

import json
import time as _time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Callable

from .crypto_feed import synthetic_bars
from .models import Bar, InstrumentSpec, Quote

SPEEDS = (1, 5, 15)
BASE_ADVANCE_SEC = 3.0  # 1x = one bar every 3 seconds


class PracticeTape:
    def __init__(self, symbol: str, bars: list[Bar], source: str = "IBKR", warmup: int = 120) -> None:
        self.symbol = symbol
        self.bars = bars
        self.source = source
        self.cursor = min(warmup, max(len(bars) - 1, 0))
        self.playing = False
        self.speed = 1
        self._last_advance = _time.monotonic()

    @property
    def at_end(self) -> bool:
        return self.cursor >= len(self.bars) - 1

    def visible(self) -> list[Bar]:
        return self.bars[: self.cursor + 1]

    @property
    def current(self) -> Bar | None:
        return self.bars[self.cursor] if self.bars else None

    def step(self, n: int = 1) -> list[Bar]:
        new: list[Bar] = []
        for _ in range(max(n, 0)):
            if self.at_end:
                self.playing = False
                break
            self.cursor += 1
            new.append(self.bars[self.cursor])
        return new

    def play(self, speed: int | None = None) -> None:
        if speed in SPEEDS:
            self.speed = speed
        self.playing = not self.at_end
        self._last_advance = _time.monotonic()

    def pause(self) -> None:
        self.playing = False

    def rewind(self, warmup: int = 120) -> None:
        self.cursor = min(warmup, max(len(self.bars) - 1, 0))
        self.playing = False

    def tick(self, now_mono: float | None = None) -> list[Bar]:
        if not self.playing:
            return []
        now_mono = now_mono if now_mono is not None else _time.monotonic()
        interval = BASE_ADVANCE_SEC / float(self.speed)
        n = int((now_mono - self._last_advance) / interval)
        if n <= 0:
            return []
        self._last_advance += n * interval
        return self.step(n)

    def jump_to_next_signal(self, has_signal: Callable[[list[Bar]], bool], max_bars: int = 600) -> list[Bar]:
        new: list[Bar] = []
        for _ in range(max_bars):
            if self.at_end:
                break
            new.extend(self.step(1))
            if has_signal(self.visible()):
                break
        self.playing = False
        return new

    def quote(self, spec: InstrumentSpec) -> Quote | None:
        b = self.current
        if b is None:
            return None
        half = spec.min_tick
        return Quote(symbol=self.symbol, bid=b.close - half, ask=b.close + half, last=b.close, bid_size=10, ask_size=10, source="TAPE", ts=_time.time())

    def to_dict(self) -> dict[str, Any]:
        cur = self.current
        return {
            "symbol": self.symbol,
            "source": self.source,
            "cursor": self.cursor,
            "total": len(self.bars),
            "playing": self.playing,
            "speed": self.speed,
            "at_end": self.at_end,
            "bar_time": cur.ts.isoformat() if cur else None,
        }


class PracticeTapeManager:
    """Holds one tape per futures root; persists real IBKR bars to a JSON cache for instant reloads."""

    def __init__(self, cache_path: Path) -> None:
        self.cache_path = cache_path
        self.tapes: dict[str, PracticeTape] = {}
        self.force_tape = False  # user toggle: practice even when Globex is open

    def load_cache(self) -> dict[str, Any]:
        if not self.cache_path.exists():
            return {}
        try:
            return json.loads(self.cache_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}

    def save_to_cache(self, symbol: str, bars: list[Bar], local_symbol: str = "") -> None:
        data = self.load_cache()
        data[symbol] = {
            "local_symbol": local_symbol,
            "fetched_at": datetime.now(UTC).isoformat(),
            "bars": [b.to_dict() for b in bars],
        }
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        self.cache_path.write_text(json.dumps(data), encoding="utf-8")

    def ensure(self, symbol: str, bars: list[Bar] | None = None, source: str = "IBKR") -> PracticeTape:
        if bars:
            self.tapes[symbol] = PracticeTape(symbol, bars, source=source)
            return self.tapes[symbol]
        if symbol in self.tapes:
            return self.tapes[symbol]
        cached = self.load_cache().get(symbol)
        if cached and cached.get("bars"):
            tape = PracticeTape(symbol, [Bar.from_dict(b) for b in cached["bars"]], source=f"IBKR CACHE {cached.get('local_symbol', '')}".strip())
        else:
            tape = PracticeTape(symbol, synthetic_bars(symbol, n=480), source="SYNTHETIC")
        self.tapes[symbol] = tape
        return tape

    def tick_all(self) -> dict[str, list[Bar]]:
        out: dict[str, list[Bar]] = {}
        for sym, tape in self.tapes.items():
            new = tape.tick()
            if new:
                out[sym] = new
        return out
