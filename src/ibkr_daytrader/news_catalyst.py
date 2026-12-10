"""News catalyst ingestion (Finnhub, RSS, IBKR news) and macro blackout filter."""

from __future__ import annotations

import os
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo

import aiohttp

from .config import TradingConfig
from .models import CatalystEvent, CatalystSummary, DirectionBias

ET_TZ = ZoneInfo("America/New_York")

BULLISH_KEYWORDS = {
    "beat": 1.0,
    "beats": 1.0,
    "upgrade": 1.2,
    "upgraded": 1.2,
    "raises guidance": 1.4,
    "raised guidance": 1.4,
    "surge": 1.0,
    "surges": 1.0,
    "record revenue": 1.2,
    "partnership": 0.9,
    "approval": 1.3,
    "approved": 1.3,
    "buyback": 0.9,
    "breakthrough": 1.1,
    "outperform": 1.0,
    "strong demand": 1.0,
    "acquisition": 0.6,
}

BEARISH_KEYWORDS = {
    "miss": -1.0,
    "misses": -1.0,
    "downgrade": -1.2,
    "downgraded": -1.2,
    "cuts guidance": -1.4,
    "cut guidance": -1.4,
    "slump": -1.0,
    "plunge": -1.1,
    "investigation": -1.2,
    "sec probe": -1.3,
    "lawsuit": -0.9,
    "recall": -1.1,
    "layoffs": -0.7,
    "offering": -1.0,
    "bankruptcy": -1.5,
    "delay": -0.8,
    "weak demand": -1.0,
    "warning": -1.0,
}

HIGH_IMPACT_MACRO_KEYWORDS = (
    "fomc",
    "federal reserve",
    "rate decision",
    "cpi",
    "consumer price index",
    "nonfarm",
    "payroll",
    "ppi",
    "gdp",
)


def _to_et(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=ET_TZ)
    return dt.astimezone(ET_TZ)


def score_headline_sentiment(headline: str) -> tuple[float, float]:
    """Return (sentiment [-1..1], magnitude [0..3]) for a headline."""
    text = headline.lower()
    sentiment = 0.0
    hits = 0
    for kw, weight in BULLISH_KEYWORDS.items():
        if kw in text:
            sentiment += weight
            hits += 1
    for kw, weight in BEARISH_KEYWORDS.items():
        if kw in text:
            sentiment += weight
            hits += 1
    # Any financial headline carries baseline catalyst relevance even if neutral
    clamped = max(-1.0, min(1.0, sentiment))
    magnitude = min(3.0, 0.8 + hits * 0.85)
    return clamped, magnitude


def score_headlines(
    symbol: str, events: list[CatalystEvent], now_et: datetime | None = None
) -> CatalystSummary:
    """Aggregate recent headlines into a 0..10 catalyst score and directional bias."""
    ref = _to_et(now_et or datetime.now(ET_TZ))
    sym = symbol.upper()
    relevant = [e for e in events if e.symbol.upper() == sym]
    if not relevant:
        return CatalystSummary(
            symbol=sym,
            score=0.0,
            bias=DirectionBias.NEUTRAL,
            top_headline="No recent catalyst",
            event_count=0,
            events=[],
        )

    weighted_sent = 0.0
    total_score = 0.0
    best_event = relevant[0]
    best_weight = -1.0

    for ev in relevant:
        age_hours = max(0.0, (ref - _to_et(ev.published_at)).total_seconds() / 3600.0)
        if age_hours > 24.0:
            continue
        recency = 1.0 if age_hours <= 2.0 else max(0.25, 1.0 - (age_hours / 24.0))
        sent, mag = score_headline_sentiment(ev.headline)
        ev.sentiment_score = sent
        contrib = mag * recency
        total_score += contrib
        weighted_sent += sent * recency
        if contrib > best_weight:
            best_weight = contrib
            best_event = ev

    final_score = round(min(10.0, total_score * 1.4), 2)
    if weighted_sent >= 0.35:
        bias = DirectionBias.BULLISH
    elif weighted_sent <= -0.35:
        bias = DirectionBias.BEARISH
    else:
        bias = DirectionBias.NEUTRAL

    return CatalystSummary(
        symbol=sym,
        score=final_score,
        bias=bias,
        top_headline=best_event.headline,
        event_count=len(relevant),
        events=relevant,
    )


class FinnhubClient:
    """Async Finnhub REST client with graceful no-op when API key is absent."""

    BASE_URL = "https://finnhub.io/api/v1"

    def __init__(self, api_key: str | None = None, env_var: str = "FINNHUB_API_KEY") -> None:
        self.api_key = api_key if api_key is not None else os.environ.get(env_var, "").strip()

    @property
    def enabled(self) -> bool:
        return bool(self.api_key)

    async def fetch_company_news(
        self, symbol: str, now_et: datetime | None = None, timeout_sec: float = 5.0
    ) -> list[CatalystEvent]:
        if not self.enabled:
            return []
        ref = _to_et(now_et or datetime.now(ET_TZ))
        from_date = (ref - timedelta(days=1)).strftime("%Y-%m-%d")
        to_date = ref.strftime("%Y-%m-%d")
        url = (
            f"{self.BASE_URL}/company-news?symbol={symbol.upper()}"
            f"&from={from_date}&to={to_date}&token={self.api_key}"
        )
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout_sec)) as session:
                async with session.get(url) as resp:
                    if resp.status != 200:
                        return []
                    items = await resp.json()
        except Exception:
            return []

        events: list[CatalystEvent] = []
        for item in (items or [])[:15]:
            headline = str(item.get("headline", "")).strip()
            if not headline:
                continue
            ts = int(item.get("datetime", 0) or 0)
            pub = (
                datetime.fromtimestamp(ts, tz=ET_TZ)
                if ts > 0
                else ref
            )
            events.append(
                CatalystEvent(
                    symbol=symbol.upper(),
                    headline=headline,
                    source=f"Finnhub:{item.get('source', 'news')}",
                    published_at=pub,
                    url=str(item.get("url", "")),
                )
            )
        return events

    async def fetch_macro_timestamps(self, timeout_sec: float = 5.0) -> list[datetime]:
        if not self.enabled:
            return []
        url = f"{self.BASE_URL}/calendar/economic?token={self.api_key}"
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout_sec)) as session:
                async with session.get(url) as resp:
                    if resp.status != 200:
                        return []
                    data = await resp.json()
        except Exception:
            return []

        out: list[datetime] = []
        for row in data.get("economicCalendar", []) if isinstance(data, dict) else []:
            country = str(row.get("country", "")).upper()
            impact = str(row.get("impact", "")).lower()
            event_name = str(row.get("event", "")).lower()
            if country != "US":
                continue
            if impact != "high" and not any(k in event_name for k in HIGH_IMPACT_MACRO_KEYWORDS):
                continue
            raw_time = str(row.get("time", "")).strip()
            if not raw_time:
                continue
            try:
                dt = datetime.fromisoformat(raw_time.replace("Z", "+00:00"))
                out.append(_to_et(dt))
            except ValueError:
                continue
        return out


async def fetch_rss_events(
    feed_urls: list[str], candidate_symbols: list[str], timeout_sec: float = 5.0
) -> list[CatalystEvent]:
    """Fetch Yahoo/CNBC/SEC RSS/Atom feeds and match against candidate tickers."""
    if not feed_urls:
        return []
    sym_set = {s.upper() for s in candidate_symbols}
    events: list[CatalystEvent] = []
    headers = {"User-Agent": "ibkr-options-daytrader/0.1 (research)"}

    async with aiohttp.ClientSession(
        timeout=aiohttp.ClientTimeout(total=timeout_sec), headers=headers
    ) as session:
        for url in feed_urls:
            try:
                async with session.get(url) as resp:
                    if resp.status != 200:
                        continue
                    xml_text = await resp.text()
            except Exception:
                continue
            events.extend(_parse_rss_or_atom(xml_text, url, sym_set))
    return events


def _parse_rss_or_atom(xml_text: str, source_url: str, sym_set: set[str]) -> list[CatalystEvent]:
    out: list[CatalystEvent] = []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return out

    now = datetime.now(ET_TZ)
    # Handle RSS <item> and Atom <entry>
    items = root.findall(".//item")
    if not items:
        items = root.findall(".//{http://www.w3.org/2005/Atom}entry")

    ticker_re = re.compile(r"\b([A-Z]{2,5})\b")
    for item in items[:30]:
        title_el = item.find("title")
        if title_el is None:
            title_el = item.find("{http://www.w3.org/2005/Atom}title")
        title = (title_el.text or "").strip() if title_el is not None else ""
        if not title:
            continue

        pub_el = item.find("pubDate")
        if pub_el is None:
            pub_el = item.find("{http://www.w3.org/2005/Atom}updated")
        pub_dt = now
        if pub_el is not None and pub_el.text:
            try:
                pub_dt = _to_et(parsedate_to_datetime(pub_el.text.strip()))
            except Exception:
                try:
                    pub_dt = _to_et(datetime.fromisoformat(pub_el.text.strip().replace("Z", "+00:00")))
                except Exception:
                    pub_dt = now

        matched = [tok for tok in ticker_re.findall(title) if tok in sym_set]
        for sym in set(matched):
            out.append(
                CatalystEvent(
                    symbol=sym,
                    headline=title,
                    source=f"RSS:{source_url.split('/')[2]}",
                    published_at=pub_dt,
                )
            )
    return out


class MacroBlackoutChecker:
    """Checks whether current ET timestamp is inside a ±N minute macro blackout window."""

    def __init__(self, event_timestamps: list[datetime], blackout_minutes: int = 15) -> None:
        self.event_timestamps = [_to_et(dt) for dt in event_timestamps]
        self.blackout_minutes = blackout_minutes

    @classmethod
    def from_config(cls, cfg: TradingConfig, extra_events: list[datetime] | None = None) -> MacroBlackoutChecker:
        parsed: list[datetime] = []
        for raw in cfg.news.macro_event_timestamps:
            try:
                parsed.append(_to_et(datetime.fromisoformat(raw)))
            except ValueError:
                continue
        if extra_events:
            parsed.extend(_to_et(dt) for dt in extra_events)
        return cls(parsed, blackout_minutes=cfg.risk.macro_blackout_minutes)

    def active_blackout(self, now_et: datetime) -> tuple[bool, str]:
        ref = _to_et(now_et)
        delta = timedelta(minutes=self.blackout_minutes)
        for ev in self.event_timestamps:
            if (ev - delta) <= ref <= (ev + delta):
                return (
                    True,
                    f"Macro blackout window active around {ev.strftime('%Y-%m-%d %H:%M %Z')} (±{self.blackout_minutes}m)",
                )
        return (False, "")


class NewsCatalystService:
    """Unified async catalyst aggregator combining Finnhub, RSS, and IBKR headlines."""

    def __init__(self, cfg: TradingConfig) -> None:
        self.cfg = cfg
        self.finnhub = FinnhubClient(env_var=cfg.news.finnhub_env_var)

    async def collect_catalysts(
        self,
        symbols: list[str],
        ibkr_events: list[CatalystEvent] | None = None,
        now_et: datetime | None = None,
    ) -> dict[str, CatalystSummary]:
        ref = _to_et(now_et or datetime.now(ET_TZ))
        all_events: list[CatalystEvent] = list(ibkr_events or [])

        if self.cfg.news.rss_feeds:
            all_events.extend(await fetch_rss_events(self.cfg.news.rss_feeds, symbols))

        if self.finnhub.enabled:
            for sym in symbols[:12]:
                all_events.extend(await self.finnhub.fetch_company_news(sym, now_et=ref))

        return {sym.upper(): score_headlines(sym, all_events, now_et=ref) for sym in symbols}
