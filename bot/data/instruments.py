"""Unified Multi-Asset Instrument Registry, Symbol Normalization, Market Hours & Watchlist Presets."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import re
from typing import Any, Literal

AssetClass = Literal["crypto", "equity", "etf", "forex", "commodity"]
DataProvider = Literal["ccxt", "yahoo"]

CRYPTO_QUOTES: tuple[str, ...] = ("USDT", "USDC", "FDUSD", "BUSD", "BTC", "ETH", "BNB")
FOREX_CURRENCIES: frozenset[str] = frozenset(
    {"EUR", "USD", "GBP", "JPY", "AUD", "NZD", "CAD", "CHF", "SGD", "IDR", "CNH", "HKD"}
)
ETF_TICKERS: frozenset[str] = frozenset(
    {
        "SPY",
        "QQQ",
        "DIA",
        "IWM",
        "VOO",
        "VTI",
        "GLD",
        "SLV",
        "USO",
        "TLT",
        "EEM",
        "EIDO",
        "EWJ",
        "SOXX",
        "SMH",
        "XLF",
        "XLE",
        "XLK",
        "ARKK",
    }
)

# Canonical alias -> (canonical_symbol, yahoo_ticker, asset_class, quote_currency, display_name)
COMMODITY_SPECS: dict[str, tuple[str, str, AssetClass, str, str]] = {
    "XAU/USD": ("XAU/USD", "GC=F", "commodity", "USD", "Gold Spot / Futures"),
    "XAUUSD": ("XAU/USD", "GC=F", "commodity", "USD", "Gold Spot / Futures"),
    "GC=F": ("XAU/USD", "GC=F", "commodity", "USD", "Gold Futures (COMEX)"),
    "GOLD": ("XAU/USD", "GC=F", "commodity", "USD", "Gold Spot / Futures"),
    "XAG/USD": ("XAG/USD", "SI=F", "commodity", "USD", "Silver Spot / Futures"),
    "XAGUSD": ("XAG/USD", "SI=F", "commodity", "USD", "Silver Spot / Futures"),
    "SI=F": ("XAG/USD", "SI=F", "commodity", "USD", "Silver Futures (COMEX)"),
    "WTI/USD": ("WTI/USD", "CL=F", "commodity", "USD", "WTI Crude Oil"),
    "USOIL/USD": ("WTI/USD", "CL=F", "commodity", "USD", "WTI Crude Oil"),
    "CL=F": ("WTI/USD", "CL=F", "commodity", "USD", "WTI Crude Oil (NYMEX)"),
    "NG/USD": ("NG/USD", "NG=F", "commodity", "USD", "Natural Gas"),
    "NG=F": ("NG/USD", "NG=F", "commodity", "USD", "Natural Gas (NYMEX)"),
    "HG=F": ("HG=F", "HG=F", "commodity", "USD", "Copper Futures"),
}

EXCHANGE_SUFFIX_QUOTES: dict[str, tuple[str, str]] = {
    ".JK": ("IDR", "IDX"),
    ".L": ("GBP", "LSE"),
    ".HK": ("HKD", "HKEX"),
    ".TO": ("CAD", "TSX"),
    ".AX": ("AUD", "ASX"),
    ".SI": ("SGD", "SGX"),
    ".T": ("JPY", "TSE"),
    ".DE": ("EUR", "EU"),
    ".PA": ("EUR", "EU"),
    ".AS": ("EUR", "EU"),
}

INSTRUMENT_NEWS_KEYWORDS: dict[str, tuple[str, ...]] = {
    # Crypto & Tokenized Gold
    "BTC": ("bitcoin", "btc", "spot etf", "satoshi", "fed", "macro"),
    "ETH": ("ethereum", "eth", "vitalik", "layer 2", "l2", "defi", "staking"),
    "SOL": ("solana", "sol", "jupiter", "phantom", "meme"),
    "BNB": ("binance", "bnb", "bsc"),
    "XRP": ("ripple", "xrp", "sec"),
    "ADA": ("cardano", "ada"),
    "DOGE": ("dogecoin", "doge", "elon musk"),
    "AVAX": ("avalanche", "avax"),
    "LINK": ("chainlink", "link", "oracle"),
    "SUI": ("sui", "move", "layer 1"),
    "TON": ("toncoin", "ton", "telegram"),
    "PAXG": ("pax gold", "paxg", "gold", "bullion", "fed", "inflation"),
    "XAUT": ("tether gold", "xaut", "gold", "bullion"),
    # Commodities & Forex
    "XAU": ("gold", "xau", "bullion", "fed", "treasury", "inflation", "safe haven"),
    "XAG": ("silver", "xag", "precious metals", "industrial"),
    "WTI": ("crude oil", "wti", "opec", "energy", "brent"),
    "NG": ("natural gas", "energy", "lng"),
    "EUR": ("euro", "ecb", "eurozone", "dollar", "fed"),
    "GBP": ("pound", "sterling", "bank of england", "boe", "uk"),
    "JPY": ("yen", "bank of japan", "boj", "jpy", "yield"),
    "IDR": ("rupiah", "bank indonesia", "bi rate", "usd/idr"),
    # Equities & ETFs
    "NVDA": ("nvidia", "nvda", "ai chip", "gpu", "semiconductor", "data center"),
    "AAPL": ("apple", "aapl", "iphone", "tim cook", "services"),
    "MSFT": ("microsoft", "msft", "azure", "ai", "copilot"),
    "GOOGL": ("google", "alphabet", "googl", "gemini", "search"),
    "AMZN": ("amazon", "amzn", "aws", "e-commerce", "cloud"),
    "META": ("meta", "facebook", "instagram", "ai"),
    "TSLA": ("tesla", "tsla", "ev", "autonomous", "elon musk"),
    "SPY": ("s&p 500", "spy", "wall street", "fed", "fomc", "cpi", "equities"),
    "QQQ": ("nasdaq", "qqq", "tech stocks", "fed", "yields"),
    "GLD": ("gold etf", "gld", "gold", "fed", "inflation"),
    "TLT": ("treasury", "bond yield", "tlt", "fed"),
    "BBCA": ("bca", "bbca", "bank central asia", "ihsg", "idx"),
    "BBRI": ("bri", "bbri", "bank rakyat indonesia", "ihsg", "idx"),
    "BMRI": ("mandiri", "bmri", "bank mandiri", "ihsg", "idx"),
    "TLKM": ("telkom", "tlkm", "ihsg", "idx"),
}

INSTRUMENT_PRESETS: list[dict[str, Any]] = [
    {
        "id": "crypto_core",
        "label": "Crypto Core",
        "badge": "CRYPTO",
        "description": "3 pair kripto likuid utama 24/7 via CCXT Binance/Bybit.",
        "symbols": ["BTC/USDT", "ETH/USDT", "SOL/USDT"],
    },
    {
        "id": "crypto_gold",
        "label": "Crypto + Emas (PAXG)",
        "badge": "CRYPTO+GOLD",
        "description": "Kombinasi kripto utama + emas tokenized PAXG/USDT di Binance.",
        "symbols": ["BTC/USDT", "ETH/USDT", "SOL/USDT", "PAXG/USDT", "BNB/USDT"],
    },
    {
        "id": "us_equities",
        "label": "Saham AS & ETF",
        "badge": "US STOCK",
        "description": "Saham teknologi & indeks ETF AS (paper trading via Yahoo Finance).",
        "symbols": ["NVDA", "AAPL", "MSFT", "SPY", "QQQ"],
    },
    {
        "id": "forex_commodities",
        "label": "Forex & Emas/Oil",
        "badge": "FX/CMDTY",
        "description": "Pair Forex utama, Emas (XAU/USD), dan Minyak WTI (24/5).",
        "symbols": ["EUR/USD", "GBP/USD", "USD/JPY", "XAU/USD", "WTI/USD"],
    },
    {
        "id": "idx_bluechips",
        "label": "Saham IDX (BEI)",
        "badge": "IDX (IDR)",
        "description": "Saham blue-chip Bursa Efek Indonesia dengan konversi exposure otomatis ke USD.",
        "symbols": ["BBCA.JK", "BBRI.JK", "BMRI.JK", "TLKM.JK"],
    },
    {
        "id": "all_weather",
        "label": "All-Weather Multi-Asset",
        "badge": "MIXED",
        "description": "Portofolio lintas kelas aset: Kripto, Emas, Indeks Saham, Teknologi & Forex.",
        "symbols": ["BTC/USDT", "PAXG/USDT", "SPY", "NVDA", "XAU/USD", "EUR/USD"],
    },
]

ASSET_CLASS_BADGES: dict[AssetClass, str] = {
    "crypto": "CRYPTO",
    "equity": "STOCK",
    "etf": "ETF",
    "forex": "FX",
    "commodity": "CMDTY",
}


@dataclass(frozen=True)
class InstrumentSpec:
    """Normalized metadata and capability flags for any tradable instrument."""

    symbol: str
    provider: DataProvider
    asset_class: AssetClass
    yahoo_symbol: str | None
    quote_currency: str
    is_24_7: bool
    market_hours_profile: str  # "24_7" | "FX_24_5" | "US" | "IDX" | "GLOBAL"
    has_orderbook: bool
    has_derivatives: bool
    display_name: str
    base_synthetic_price: float

    @property
    def badge(self) -> str:
        return ASSET_CLASS_BADGES.get(self.asset_class, "ASSET")

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "provider": self.provider,
            "asset_class": self.asset_class,
            "badge": self.badge,
            "yahoo_symbol": self.yahoo_symbol,
            "quote_currency": self.quote_currency,
            "is_24_7": self.is_24_7,
            "market_hours_profile": self.market_hours_profile,
            "has_orderbook": self.has_orderbook,
            "has_derivatives": self.has_derivatives,
            "display_name": self.display_name,
        }


def normalize_instrument_symbol(raw: str) -> str:
    """Normalize user-entered crypto, forex, commodity, ETF, or equity tickers cleanly."""
    clean = str(raw or "").strip().upper()
    if not clean:
        return ""

    if clean in COMMODITY_SPECS:
        return COMMODITY_SPECS[clean][0]

    # Yahoo-style FX ticker (e.g. EURUSD=X -> EUR/USD)
    if clean.endswith("=X") and len(clean) == 8 and clean[:3].isalpha() and clean[3:6].isalpha():
        return f"{clean[:3]}/{clean[3:6]}"

    # Concatenated 6-char FX ticker (e.g. EURUSD -> EUR/USD)
    if len(clean) == 6 and clean[:3] in FOREX_CURRENCIES and clean[3:] in FOREX_CURRENCIES:
        return f"{clean[:3]}/{clean[3:]}"

    # Separated pair (BTC-USDT, EUR_USD, BTC/USDT, AAPL/USD)
    if "/" not in clean:
        for sep in ("-", "_"):
            if sep in clean and not clean.startswith("^") and "." not in clean:
                left, right = clean.split(sep, 1)
                if right in CRYPTO_QUOTES or (left in FOREX_CURRENCIES and right in FOREX_CURRENCIES):
                    clean = f"{left}/{right}"
                    break

    # Concatenated crypto ticker (e.g. BTCUSDT -> BTC/USDT, EURUSDT -> EUR/USDT)
    # Only auto-split stablecoin suffixes to avoid breaking equity/LST tickers like STETH or CBETH
    if "/" not in clean and "." not in clean and "=" not in clean and not clean.startswith("^"):
        for q in ("USDT", "USDC", "FDUSD", "BUSD"):
            if clean.endswith(q) and len(clean) > len(q) + 1:
                base = clean[: -len(q)]
                if clean not in ETF_TICKERS:
                    return f"{base}/{q}"

    return clean


def _synthetic_anchor_price(symbol: str, asset_class: AssetClass, quote_currency: str) -> float:
    s = symbol.upper()
    if "BTC" in s:
        return 65000.0
    if "ETH" in s:
        return 3200.0
    if "SOL" in s:
        return 160.0
    if "PAXG" in s or "XAUT" in s or "XAU" in s or "GC=F" in s:
        return 2650.0
    if "XAG" in s or "SI=F" in s:
        return 31.0
    if "WTI" in s or "CL=F" in s:
        return 71.0
    if "BNB" in s:
        return 620.0
    if asset_class == "forex":
        if quote_currency == "JPY":
            return 152.0
        if quote_currency == "IDR":
            return 16200.0
        return 1.085
    if quote_currency == "IDR":
        return 9500.0
    if asset_class == "etf":
        return 540.0 if "SPY" in s or "QQQ" in s else 230.0
    if asset_class == "equity":
        return 210.0
    return 100.0


def resolve_instrument(symbol: str) -> InstrumentSpec:
    """Resolve any ticker into its data provider, asset class, currency, and market schedule."""
    sym = normalize_instrument_symbol(symbol) or "BTC/USDT"

    if sym in COMMODITY_SPECS:
        canon, yahoo_tk, asset_cls, quote_cur, disp = COMMODITY_SPECS[sym]
        return InstrumentSpec(
            symbol=canon,
            provider="yahoo",
            asset_class=asset_cls,
            yahoo_symbol=yahoo_tk,
            quote_currency=quote_cur,
            is_24_7=False,
            market_hours_profile="FX_24_5",
            has_orderbook=False,
            has_derivatives=False,
            display_name=disp,
            base_synthetic_price=_synthetic_anchor_price(canon, asset_cls, quote_cur),
        )

    if "/" in sym:
        base, quote = sym.split("/", 1)
        if base in ("PAXG", "XAUT") and quote in CRYPTO_QUOTES:
            return InstrumentSpec(
                symbol=sym,
                provider="ccxt",
                asset_class="commodity",
                yahoo_symbol=None,
                quote_currency=quote,
                is_24_7=True,
                market_hours_profile="24_7",
                has_orderbook=True,
                has_derivatives=True,
                display_name=f"{base} Tokenized Gold ({sym})",
                base_synthetic_price=_synthetic_anchor_price(sym, "commodity", quote),
            )
        if base in FOREX_CURRENCIES and quote in FOREX_CURRENCIES:
            return InstrumentSpec(
                symbol=sym,
                provider="yahoo",
                asset_class="forex",
                yahoo_symbol=f"{base}{quote}=X",
                quote_currency=quote,
                is_24_7=False,
                market_hours_profile="FX_24_5",
                has_orderbook=False,
                has_derivatives=False,
                display_name=f"{base}/{quote} Forex",
                base_synthetic_price=_synthetic_anchor_price(sym, "forex", quote),
            )
        if quote == "USD" and base not in FOREX_CURRENCIES and not re.match(r"^[A-Z0-9]{2,5}$", base) is None:
            # Treat plain CRYPTO/USDT as ccxt, unless explicitly equity/etf like AAPL/USD
            if base in ETF_TICKERS:
                return InstrumentSpec(
                    symbol=base,
                    provider="yahoo",
                    asset_class="etf",
                    yahoo_symbol=base,
                    quote_currency="USD",
                    is_24_7=False,
                    market_hours_profile="US",
                    has_orderbook=False,
                    has_derivatives=False,
                    display_name=f"{base} ETF",
                    base_synthetic_price=_synthetic_anchor_price(base, "etf", "USD"),
                )
        # Default slash pair -> CCXT crypto
        return InstrumentSpec(
            symbol=sym,
            provider="ccxt",
            asset_class="crypto",
            yahoo_symbol=None,
            quote_currency=quote,
            is_24_7=True,
            market_hours_profile="24_7",
            has_orderbook=True,
            has_derivatives=True,
            display_name=f"{base}/{quote} Crypto",
            base_synthetic_price=_synthetic_anchor_price(sym, "crypto", quote),
        )

    # Non-slash ticker: Regional equities, US equities, ETFs, or raw Yahoo futures
    for suffix, (quote_cur, profile) in EXCHANGE_SUFFIX_QUOTES.items():
        if sym.endswith(suffix):
            return InstrumentSpec(
                symbol=sym,
                provider="yahoo",
                asset_class="equity",
                yahoo_symbol=sym,
                quote_currency=quote_cur,
                is_24_7=False,
                market_hours_profile=profile,
                has_orderbook=False,
                has_derivatives=False,
                display_name=f"{sym} Equity ({profile})",
                base_synthetic_price=_synthetic_anchor_price(sym, "equity", quote_cur),
            )

    if sym in ETF_TICKERS or sym.startswith("^"):
        return InstrumentSpec(
            symbol=sym,
            provider="yahoo",
            asset_class="etf",
            yahoo_symbol=sym,
            quote_currency="USD",
            is_24_7=False,
            market_hours_profile="US",
            has_orderbook=False,
            has_derivatives=False,
            display_name=f"{sym} ETF / Index",
            base_synthetic_price=_synthetic_anchor_price(sym, "etf", "USD"),
        )

    return InstrumentSpec(
        symbol=sym,
        provider="yahoo",
        asset_class="equity",
        yahoo_symbol=sym,
        quote_currency="USD",
        is_24_7=False,
        market_hours_profile="US",
        has_orderbook=False,
        has_derivatives=False,
        display_name=f"{sym} Stock (US)",
        base_synthetic_price=_synthetic_anchor_price(sym, "equity", "USD"),
    )


def is_market_open_utc(spec: InstrumentSpec, now_utc: datetime | None = None) -> bool:
    """Return True if the instrument's exchange is currently in regular/active session."""
    if spec.is_24_7 or spec.market_hours_profile == "24_7":
        return True

    now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    wd = now.weekday()  # Mon=0 ... Sun=6
    hm = now.hour * 60 + now.minute

    if spec.market_hours_profile == "FX_24_5":
        # Open Sunday 22:00 UTC through Friday 22:00 UTC
        if wd == 5:
            return False
        if wd == 6:
            return hm >= 22 * 60
        if wd == 4:
            return hm <= 22 * 60
        return True

    if wd >= 5:
        return False

    if spec.market_hours_profile == "IDX":
        # IDX regular session ~09:00-16:00 WIB => 02:00-09:00 UTC (with buffer)
        return 1 * 60 + 50 <= hm <= 9 * 60 + 15

    if spec.market_hours_profile == "US":
        # Covers EDT (13:30-20:00 UTC) and EST (14:30-21:00 UTC)
        return 13 * 60 + 20 <= hm <= 21 * 60 + 10

    return True


def get_asset_news_keywords(symbol: str) -> tuple[str, ...]:
    """Return search keywords for RSS filtering tailored to the instrument's asset class."""
    spec = resolve_instrument(symbol)
    base = spec.symbol.split("/")[0].split(".")[0].replace("^", "").upper()
    if base in INSTRUMENT_NEWS_KEYWORDS:
        return INSTRUMENT_NEWS_KEYWORDS[base]
    if spec.asset_class == "crypto":
        return (base.lower(), "crypto", "bitcoin")
    if spec.asset_class == "forex":
        quote = spec.quote_currency.lower()
        return (base.lower(), quote, "forex", "central bank", "fed")
    if spec.asset_class == "commodity":
        return (base.lower(), "gold", "oil", "commodities", "fed")
    return (base.lower(), spec.display_name.lower(), "stocks", "earnings", "fed")
