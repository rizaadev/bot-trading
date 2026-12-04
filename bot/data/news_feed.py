"""Free multi-asset financial & crypto news RSS aggregator for AI context and sentiment fallback."""

from __future__ import annotations

import logging
import re
import time
import xml.etree.ElementTree as ET
from typing import Any

import httpx
from pydantic import BaseModel

from bot.data.instruments import INSTRUMENT_NEWS_KEYWORDS, get_asset_news_keywords, resolve_instrument

logger = logging.getLogger(__name__)

CRYPTO_RSS_SOURCES: list[tuple[str, str]] = [
    ("CoinDesk", "https://www.coindesk.com/arc/outboundfeeds/rss/"),
    ("Cointelegraph", "https://cointelegraph.com/rss"),
]

GLOBAL_MARKETS_RSS_SOURCES: list[tuple[str, str]] = [
    ("Yahoo Finance", "https://finance.yahoo.com/news/rssindex"),
    ("CNBC Markets", "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=15839069"),
]

RSS_SOURCES: list[tuple[str, str]] = CRYPTO_RSS_SOURCES + GLOBAL_MARKETS_RSS_SOURCES

ASSET_KEYWORDS: dict[str, tuple[str, ...]] = INSTRUMENT_NEWS_KEYWORDS


class NewsItem(BaseModel):
    title: str
    source: str
    published: str = ""
    link: str = ""
    summary: str = ""


def _strip_html(text: str) -> str:
    cleaned = re.sub(r"<[^>]+>", " ", text or "")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:240]


class NewsFeedService:
    """Fetches and caches recent crypto headlines from public RSS feeds."""

    def __init__(self, cache_ttl_sec: int = 300, offline_mode: bool = False) -> None:
        self.cache_ttl_sec = cache_ttl_sec
        self.offline_mode = offline_mode
        self._cached_at: float = 0.0
        self._cached_items: list[NewsItem] = []

    def fetch_recent_news(self, symbol: str | None = None, limit: int = 10) -> list[NewsItem]:
        """Return recent crypto news, optionally filtered for a specific trading symbol."""
        if self.offline_mode:
            return []

        now = time.time()
        if not self._cached_items or (now - self._cached_at) > self.cache_ttl_sec:
            items: list[NewsItem] = []
            for source_name, url in RSS_SOURCES:
                items.extend(self._fetch_single_rss(source_name, url))
            if items:
                self._cached_items = items
                self._cached_at = now

        if not symbol:
            return self._cached_items[:limit]

        spec = resolve_instrument(symbol)
        keywords = get_asset_news_keywords(symbol)
        matched: list[NewsItem] = []
        sector: list[NewsItem] = []
        general: list[NewsItem] = []

        crypto_sources = {name for name, _ in CRYPTO_RSS_SOURCES}
        for item in self._cached_items:
            blob = f"{item.title} {item.summary}".lower()
            if any(kw in blob for kw in keywords):
                matched.append(item)
            elif spec.asset_class == "crypto" and item.source in crypto_sources:
                sector.append(item)
            elif spec.asset_class != "crypto" and item.source not in crypto_sources:
                sector.append(item)
            else:
                general.append(item)

        combined = (matched + sector)[:limit]
        if len(combined) < limit:
            combined.extend(general[: limit - len(combined)])
        return combined

    def _fetch_single_rss(self, source_name: str, url: str) -> list[NewsItem]:
        try:
            with httpx.Client(timeout=6.0, follow_redirects=True) as client:
                resp = client.get(url, headers={"User-Agent": "AI-Crypto-Bot/0.1"})
                resp.raise_for_status()
            root = ET.fromstring(resp.text)
            items: list[NewsItem] = []
            for elem in root.findall(".//item")[:15]:
                title = (elem.findtext("title") or "").strip()
                if not title:
                    continue
                items.append(
                    NewsItem(
                        title=title,
                        source=source_name,
                        published=(elem.findtext("pubDate") or "").strip(),
                        link=(elem.findtext("link") or "").strip(),
                        summary=_strip_html(elem.findtext("description") or ""),
                    )
                )
            return items
        except Exception as exc:  # noqa: BLE001
            logger.debug("RSS fetch failed for %s: %s", source_name, exc)
            return []

    def as_dicts(self, symbol: str | None = None, limit: int = 10) -> list[dict[str, Any]]:
        return [item.model_dump() for item in self.fetch_recent_news(symbol=symbol, limit=limit)]
