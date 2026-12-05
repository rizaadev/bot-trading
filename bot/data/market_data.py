"""Unified market data provider supporting Crypto (CCXT) and Multi-Asset (Yahoo Finance) with SQLite caching."""

from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from typing import Any

import ccxt
import httpx
import numpy as np
import pandas as pd

from bot.data.instruments import is_market_open_utc, normalize_instrument_symbol, resolve_instrument
from bot.database import Database

logger = logging.getLogger(__name__)

TIMEFRAME_MS: dict[str, int] = {
    "1s": 1_000,
    "1m": 60_000,
    "3m": 180_000,
    "5m": 300_000,
    "15m": 900_000,
    "30m": 1_800_000,
    "1h": 3_600_000,
    "2h": 7_200_000,
    "4h": 14_400_000,
    "6h": 21_600_000,
    "12h": 43_200_000,
    "1d": 86_400_000,
    "3d": 259_200_000,
    "1w": 604_800_000,
    "1M": 2_592_000_000,
}

FALLBACK_EXCHANGES = ("binance", "bybit", "okx", "kucoin")

YAHOO_INTERVAL_CONFIG: dict[str, tuple[str, str]] = {
    "1s": ("1m", "1d"),
    "1m": ("1m", "7d"),
    "3m": ("1m", "7d"),
    "5m": ("5m", "60d"),
    "15m": ("15m", "60d"),
    "30m": ("30m", "60d"),
    "1h": ("1h", "730d"),
    "2h": ("1h", "730d"),
    "4h": ("1h", "730d"),
    "6h": ("1h", "730d"),
    "12h": ("1h", "730d"),
    "1d": ("1d", "5y"),
    "3d": ("1d", "5y"),
    "1w": ("1wk", "10y"),
    "1M": ("1mo", "max"),
}

OFFLINE_QUOTE_USD_RATES: dict[str, float] = {
    "USD": 1.0,
    "USDT": 1.0,
    "USDC": 1.0,
    "FDUSD": 1.0,
    "BUSD": 1.0,
    "IDR": 1.0 / 16200.0,
    "JPY": 1.0 / 152.0,
    "EUR": 1.085,
    "GBP": 1.27,
    "AUD": 0.65,
    "CAD": 0.72,
    "CHF": 1.13,
    "SGD": 0.74,
    "HKD": 1.0 / 7.8,
}


def generate_synthetic_ohlcv(
    bars: int = 800,
    start_price: float = 65000.0,
    timeframe: str = "1h",
    seed: int = 42,
) -> pd.DataFrame:
    """Generate realistic multi-regime synthetic OHLCV data for offline tests/demos."""
    rng = np.random.default_rng(seed)
    step_ms = TIMEFRAME_MS.get(timeframe, 3_600_000)
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    start_ms = (now_ms // step_ms) * step_ms - bars * step_ms

    # Smooth regime wave + trend + volatility clustering
    t = np.arange(bars, dtype=float)
    drift = 0.00015 + 0.0012 * np.sin(2.0 * np.pi * t / 180.0) + 0.0006 * np.cos(2.0 * np.pi * t / 65.0)
    vol = 0.0065 + 0.0035 * np.abs(np.sin(2.0 * np.pi * t / 120.0))
    shocks = rng.normal(0.0, 1.0, size=bars) * vol
    log_ret = drift + shocks

    closes = start_price * np.exp(np.cumsum(log_ret))
    opens = np.empty_like(closes)
    opens[0] = start_price
    opens[1:] = closes[:-1] * (1.0 + rng.normal(0.0, 0.0006, size=bars - 1))

    spread = np.abs(rng.normal(0.0035, 0.002, size=bars))
    highs = np.maximum(opens, closes) * (1.0 + spread)
    lows = np.minimum(opens, closes) * (1.0 - spread)
    volumes = 150.0 * (1.0 + 3.0 * np.abs(log_ret) / np.maximum(vol, 1e-6)) * rng.lognormal(0.0, 0.35, size=bars)
    timestamps = start_ms + np.arange(bars, dtype=np.int64) * step_ms

    return pd.DataFrame(
        {
            "timestamp": timestamps,
            "open": opens.astype(float),
            "high": highs.astype(float),
            "low": lows.astype(float),
            "close": closes.astype(float),
            "volume": volumes.astype(float),
        }
    )


class MarketDataService:
    """Fetches public OHLCV and ticker prices via CCXT with local SQLite caching."""

    def __init__(
        self,
        db: Database,
        exchange_id: str = "binance",
        offline_mode: bool = False,
    ) -> None:
        self.db = db
        self.exchange_id = exchange_id.lower().strip()
        self.offline_mode = offline_mode
        self._clients: dict[str, ccxt.Exchange] = {}
        self._quote_cache: dict[str, tuple[float, float]] = {}
        self._fx_cache: dict[str, tuple[float, float]] = {}
        self._yahoo_fetch_ts: dict[tuple[str, str], float] = {}

    def _cache_source_key(self, symbol: str) -> str:
        spec = resolve_instrument(symbol)
        return "yahoo" if spec.provider == "yahoo" else self.exchange_id

    @staticmethod
    def _yahoo_chart_request(yahoo_symbol: str, interval: str, range_str: str) -> dict[str, Any]:
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{yahoo_symbol}"
        headers = {"User-Agent": "Mozilla/5.0 (compatible; OctaviqBot/7.3)"}
        with httpx.Client(timeout=12.0, follow_redirects=True) as client:
            resp = client.get(url, params={"interval": interval, "range": range_str}, headers=headers)
            resp.raise_for_status()
            return resp.json()

    def _fetch_yahoo_ohlcv_tuples(
        self, yahoo_symbol: str, timeframe: str, limit: int
    ) -> list[tuple[int, float, float, float, float, float]]:
        y_interval, y_range = YAHOO_INTERVAL_CONFIG.get(timeframe, ("1h", "730d"))
        payload = self._yahoo_chart_request(yahoo_symbol, y_interval, y_range)
        results = (payload.get("chart") or {}).get("result") or []
        if not results:
            return []
        res0 = results[0]
        timestamps = res0.get("timestamp") or []
        quote = ((res0.get("indicators") or {}).get("quote") or [{}])[0]
        opens = quote.get("open") or []
        highs = quote.get("high") or []
        lows = quote.get("low") or []
        closes = quote.get("close") or []
        volumes = quote.get("volume") or []

        rows: list[tuple[int, float, float, float, float, float]] = []
        n = min(len(timestamps), len(closes))
        for i in range(n):
            ts_s = timestamps[i]
            c = closes[i]
            if ts_s is None or c is None:
                continue
            o = opens[i] if i < len(opens) and opens[i] is not None else c
            h = highs[i] if i < len(highs) and highs[i] is not None else max(o, c)
            l_px = lows[i] if i < len(lows) and lows[i] is not None else min(o, c)
            v = volumes[i] if i < len(volumes) and volumes[i] is not None else 0.0
            try:
                rows.append((int(ts_s) * 1000, float(o), float(h), float(l_px), float(c), max(0.0, float(v))))
            except (TypeError, ValueError):
                continue

        resample_rules = {"3m": "3min", "2h": "2h", "4h": "4h", "6h": "6h", "12h": "12h", "3d": "3D"}
        if timeframe in resample_rules and rows:
            rule = resample_rules[timeframe]
            raw_df = pd.DataFrame(rows, columns=["timestamp", "open", "high", "low", "close", "volume"])
            raw_df["dt"] = pd.to_datetime(raw_df["timestamp"], unit="ms", utc=True)
            raw_df = raw_df.set_index("dt")
            resamp = (
                raw_df.resample(rule)
                .agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"})
                .dropna(subset=["open", "high", "low", "close"])
            )
            rows = [
                (
                    int(idx.timestamp() * 1000),
                    float(r["open"]),
                    float(r["high"]),
                    float(r["low"]),
                    float(r["close"]),
                    float(r["volume"]),
                )
                for idx, r in resamp.iterrows()
            ]
        return rows[-(limit + 5) :] if rows else []

    def get_quote_to_usd(self, symbol: str) -> float:
        """Return conversion multiplier from the instrument's quote currency into USD."""
        spec = resolve_instrument(symbol)
        cur = spec.quote_currency.upper().strip()
        if cur in ("USD", "USDT", "USDC", "FDUSD", "BUSD"):
            return 1.0
        now = time.time()
        cached = self._fx_cache.get(cur)
        if cached and (now - cached[1]) < 600.0:
            return cached[0]

        rate = OFFLINE_QUOTE_USD_RATES.get(cur, 1.0)
        if cur in ("BTC", "ETH", "BNB", "SOL"):
            fallback_crypto = {"BTC": 65000.0, "ETH": 3200.0, "BNB": 620.0, "SOL": 160.0}[cur]
            if self.offline_mode:
                rate = fallback_crypto
            else:
                try:
                    rate = self.fetch_ticker_price(f"{cur}/USDT")
                except Exception:  # noqa: BLE001
                    rate = fallback_crypto
        elif not self.offline_mode:
            try:
                payload = self._yahoo_chart_request(f"USD{cur}=X", "1h", "5d")
                res = (payload.get("chart") or {}).get("result") or []
                px = float((res[0].get("meta") or {}).get("regularMarketPrice") or 0.0) if res else 0.0
                if px > 0:
                    rate = 1.0 / px
            except Exception as exc:  # noqa: BLE001
                logger.debug("FX USD%s=X lookup failed, using fallback rate %.6g: %s", cur, rate, exc)

        self._fx_cache[cur] = (float(rate), now)
        return float(rate)

    def _get_client(self, exchange_id: str) -> ccxt.Exchange:
        if exchange_id not in self._clients:
            exchange_cls = getattr(ccxt, exchange_id, None)
            if exchange_cls is None:
                raise ValueError(f"Unsupported CCXT exchange: {exchange_id}")
            self._clients[exchange_id] = exchange_cls(
                {
                    "enableRateLimit": True,
                    "timeout": 12000,
                    "options": {"defaultType": "spot"},
                }
            )
        return self._clients[exchange_id]

    def _exchange_order(self) -> list[str]:
        order = [self.exchange_id]
        for ex in FALLBACK_EXCHANGES:
            if ex not in order:
                order.append(ex)
        return order

    def fetch_ohlcv(
        self,
        symbol: str,
        timeframe: str = "1h",
        limit: int = 1000,
        use_cache: bool = True,
        force_refresh: bool = False,
    ) -> pd.DataFrame:
        """Fetch historical OHLCV candles from CCXT or Yahoo Finance with SQLite caching."""
        spec = resolve_instrument(symbol)
        symbol = spec.symbol
        cache_source = self._cache_source_key(symbol)
        step_ms = TIMEFRAME_MS.get(timeframe, 3_600_000)

        if self.offline_mode:
            cached = self.db.get_ohlcv(cache_source, symbol, timeframe, limit=limit)
            if len(cached) >= min(limit, 300):
                return pd.DataFrame(cached)
            seed = sum(ord(ch) for ch in f"{symbol}:{timeframe}")
            base = spec.base_synthetic_price
            df = generate_synthetic_ohlcv(bars=limit, start_price=base, timeframe=timeframe, seed=seed)
            rows = [
                (int(r.timestamp), r.open, r.high, r.low, r.close, r.volume)
                for r in df.itertuples(index=False)
            ]
            self.db.upsert_ohlcv(cache_source, symbol, timeframe, rows)
            return df

        cached_rows = self.db.get_ohlcv(cache_source, symbol, timeframe, limit=limit) if use_cache else []
        now_ms = int(time.time() * 1000)

        fresh_window_ms = step_ms if spec.is_24_7 else (step_ms if is_market_open_utc(spec) else max(step_ms, 900_000))
        last_yahoo_ts = self._yahoo_fetch_ts.get((symbol, timeframe), 0.0)
        yahoo_offhours_fresh = (
            spec.provider == "yahoo"
            and not is_market_open_utc(spec)
            and last_yahoo_ts > 0.0
            and (time.time() - last_yahoo_ts) < 900.0
        )
        if (
            use_cache
            and not force_refresh
            and len(cached_rows) >= min(limit, 300 if spec.provider == "yahoo" else limit)
            and ((now_ms - int(cached_rows[-1]["timestamp"])) < fresh_window_ms or yahoo_offhours_fresh)
        ):
            return self._rows_to_df(cached_rows[-limit:])

        if spec.provider == "yahoo":
            try:
                yahoo_sym = spec.yahoo_symbol or symbol
                clean_tuples = self._fetch_yahoo_ohlcv_tuples(yahoo_sym, timeframe, limit)
                if clean_tuples:
                    self.db.upsert_ohlcv(cache_source, symbol, timeframe, clean_tuples)
                    self._yahoo_fetch_ts[(symbol, timeframe)] = time.time()
                merged = self.db.get_ohlcv(cache_source, symbol, timeframe, limit=limit)
                if merged:
                    return self._rows_to_df(merged)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Yahoo Finance fetch failed for %s (%s): %s", symbol, timeframe, exc)
                if cached_rows:
                    return self._rows_to_df(cached_rows[-limit:])
                raise RuntimeError(f"Gagal mengambil data pasar multi-aset {symbol}: {exc}") from exc

        if timeframe == "1s" and spec.provider == "ccxt":
            fetched_rows = self._fetch_binance_1s_klines(symbol, limit=limit)
            if fetched_rows:
                clean_tuples = [
                    (int(b[0]), float(b[1]), float(b[2]), float(b[3]), float(b[4]), float(b[5]))
                    for b in fetched_rows
                    if len(b) >= 6 and b[4] is not None
                ]
                if clean_tuples:
                    self.db.upsert_ohlcv(cache_source, symbol, timeframe, clean_tuples)
            merged_1s = self.db.get_ohlcv(cache_source, symbol, timeframe, limit=limit)
            if merged_1s:
                return self._rows_to_df(merged_1s)

        # Determine how far back to pull from CCXT exchange
        fetched_rows = []
        last_error: Exception | None = None

        ex_order = self._exchange_order() if timeframe != "1s" else ["binance"]
        for ex_id in ex_order:
            try:
                client = self._get_client(ex_id)
                if cached_rows and not force_refresh and len(cached_rows) >= limit - 50:
                    since = int(cached_rows[-1]["timestamp"]) - 2 * step_ms
                    batch = client.fetch_ohlcv(symbol, timeframe=timeframe, since=since, limit=200)
                    fetched_rows = batch or []
                else:
                    since = now_ms - (limit + 5) * step_ms
                    all_bars: list[list[Any]] = []
                    per_call = 1000 if ex_id == "binance" else 500
                    max_batches = max(12, (limit // per_call) + 4)
                    cursor = since
                    for _ in range(max_batches):
                        batch = client.fetch_ohlcv(
                            symbol, timeframe=timeframe, since=cursor, limit=per_call
                        )
                        if not batch:
                            break
                        all_bars.extend(batch)
                        last_ts = int(batch[-1][0])
                        if len(batch) < 2 or last_ts <= cursor or len(all_bars) >= limit + 50:
                            break
                        cursor = last_ts + step_ms
                    fetched_rows = all_bars

                if fetched_rows:
                    clean_tuples = [
                        (int(b[0]), float(b[1]), float(b[2]), float(b[3]), float(b[4]), float(b[5]))
                        for b in fetched_rows
                        if len(b) >= 6 and b[4] is not None
                    ]
                    self.db.upsert_ohlcv(cache_source, symbol, timeframe, clean_tuples)
                    break
            except Exception as exc:  # noqa: BLE001
                last_error = exc
                logger.warning("Exchange %s failed fetching %s %s: %s", ex_id, symbol, timeframe, exc)

        merged = self.db.get_ohlcv(cache_source, symbol, timeframe, limit=limit)
        if merged:
            return self._rows_to_df(merged)

        if last_error:
            logger.error("All exchanges failed for %s (%s). Last error: %s", symbol, timeframe, last_error)
            raise RuntimeError(f"Gagal mengambil data pasar {symbol}: {last_error}") from last_error

        raise RuntimeError(f"Data OHLCV kosong untuk {symbol} ({timeframe}).")

    def fetch_ticker_price(self, symbol: str) -> float:
        """Fetch live last price from CCXT exchange or Yahoo Finance quote."""
        spec = resolve_instrument(symbol)
        symbol = spec.symbol
        cache_source = self._cache_source_key(symbol)

        if self.offline_mode:
            cached = self.db.get_ohlcv(cache_source, symbol, "1h", limit=1)
            if cached:
                return float(cached[-1]["close"])
            return spec.base_synthetic_price

        if spec.provider == "yahoo":
            now = time.time()
            q_cached = self._quote_cache.get(symbol)
            if q_cached and (now - q_cached[1]) < 15.0:
                return q_cached[0]
            try:
                yahoo_sym = spec.yahoo_symbol or symbol
                payload = self._yahoo_chart_request(yahoo_sym, "1h", "5d")
                res = (payload.get("chart") or {}).get("result") or []
                if res:
                    meta = res[0].get("meta") or {}
                    price = float(meta.get("regularMarketPrice") or 0.0)
                    if price <= 0.0:
                        closes = [c for c in (((res[0].get("indicators") or {}).get("quote") or [{}])[0].get("close") or []) if c is not None]
                        if closes:
                            price = float(closes[-1])
                    if price > 0.0:
                        self._quote_cache[symbol] = (price, now)
                        return price
            except Exception as exc:  # noqa: BLE001
                logger.warning("Yahoo quote failed for %s: %s", symbol, exc)
            cached = self.db.get_ohlcv(cache_source, symbol, "1h", limit=1)
            if cached:
                return float(cached[-1]["close"])
            raise RuntimeError(f"Tidak bisa mengambil harga live untuk {symbol}.")

        for ex_id in self._exchange_order():
            try:
                client = self._get_client(ex_id)
                ticker = client.fetch_ticker(symbol)
                price = ticker.get("last") or ticker.get("close") or ticker.get("ask") or ticker.get("bid")
                if price and float(price) > 0:
                    return float(price)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Ticker failed on %s for %s: %s", ex_id, symbol, exc)

        cached = self.db.get_ohlcv(cache_source, symbol, "1h", limit=1)
        if cached:
            return float(cached[-1]["close"])
        raise RuntimeError(f"Tidak bisa mengambil harga live untuk {symbol}.")

    def fetch_order_book(self, symbol: str, depth: int = 10) -> dict[str, Any]:
        """Fetch top-N order book depth, spread, and OBI (with quote-book synthetic fallback for non-CCXT)."""
        spec = resolve_instrument(symbol)
        sym = spec.symbol
        cache_source = self._cache_source_key(sym)
        n_levels = max(3, min(25, int(depth or 10)))
        now_iso = datetime.now(timezone.utc).replace(microsecond=0).isoformat()

        def _pack_book(
            raw_bids: list[list[float]], raw_asks: list[list[float]], source: str
        ) -> dict[str, Any]:
            bids_out = []
            asks_out = []
            bid_usd = 0.0
            ask_usd = 0.0
            metric_cap = max(50, n_levels)
            for idx, lvl in enumerate(raw_bids[:metric_cap]):
                if len(lvl) < 2:
                    continue
                px, qty = float(lvl[0]), float(lvl[1])
                if px > 0 and qty > 0:
                    usd = px * qty
                    bid_usd += usd
                    if len(bids_out) < n_levels:
                        bids_out.append({"price": round(px, 6), "qty": round(qty, 6), "usd": round(usd, 2)})
            for idx, lvl in enumerate(raw_asks[:metric_cap]):
                if len(lvl) < 2:
                    continue
                px, qty = float(lvl[0]), float(lvl[1])
                if px > 0 and qty > 0:
                    usd = px * qty
                    ask_usd += usd
                    if len(asks_out) < n_levels:
                        asks_out.append({"price": round(px, 6), "qty": round(qty, 6), "usd": round(usd, 2)})

            best_bid = bids_out[0]["price"] if bids_out else 0.0
            best_ask = asks_out[0]["price"] if asks_out else 0.0
            mid = (best_bid + best_ask) / 2.0 if (best_bid > 0 and best_ask > 0) else max(best_bid, best_ask)
            spread_pct = ((best_ask - best_bid) / mid) if (mid > 0 and best_ask >= best_bid) else 0.0
            tot_usd = bid_usd + ask_usd
            obi = ((bid_usd - ask_usd) / tot_usd) if tot_usd > 0 else 0.0

            return {
                "symbol": sym,
                "source": source,
                "is_synthetic": source in ("SYNTHETIC_FALLBACK", "OFFLINE_SYNTHETIC", "MARKET_QUOTE_BOOK"),
                "bids": bids_out,
                "asks": asks_out,
                "best_bid": round(best_bid, 6),
                "best_ask": round(best_ask, 6),
                "mid_price": round(mid, 6),
                "spread_pct": round(spread_pct, 6),
                "bid_depth_usd": round(bid_usd, 2),
                "ask_depth_usd": round(ask_usd, 2),
                "obi": round(obi, 4),
                "timestamp": now_iso,
            }

        if not self.offline_mode and spec.has_orderbook and spec.provider == "ccxt":
            fetch_cap = max(50, n_levels)
            for ex_id in self._exchange_order():
                try:
                    client = self._get_client(ex_id)
                    ob = client.fetch_order_book(sym, limit=fetch_cap)
                    bids = ob.get("bids") or []
                    asks = ob.get("asks") or []
                    if bids and asks:
                        return _pack_book(bids, asks, source=f"{ex_id.upper()}_LIVE")
                except Exception as exc:  # noqa: BLE001
                    logger.debug("Order book fetch failed on %s for %s: %s", ex_id, sym, exc)

        # Deterministic synthetic order book anchored to latest cached/live price (offline, fallback, or non-L2 asset)
        try:
            ref_price = self.fetch_ticker_price(sym)
        except Exception:  # noqa: BLE001
            ref_price = spec.base_synthetic_price
        cached = self.db.get_ohlcv(cache_source, sym, "1h", limit=5)
        bias = 0.0
        if len(cached) >= 2:
            prev_c = float(cached[-2]["close"])
            last_c = float(cached[-1]["close"])
            if prev_c > 0:
                bias = max(-0.22, min(0.22, (last_c - prev_c) / prev_c * 8.0))

        base_step = max(ref_price * (0.00012 if not spec.has_orderbook else 0.00018), 1e-6)
        base_notional = 45_000.0 if "BTC" in sym else (28_000.0 if "ETH" in sym else (50_000.0 if not spec.has_orderbook else 16_000.0))
        syn_bids: list[list[float]] = []
        syn_asks: list[list[float]] = []
        for idx in range(n_levels):
            lvl_mult = 1.0 + idx * 0.35
            b_px = max(ref_price - base_step * (idx + 0.5), 1e-6)
            a_px = ref_price + base_step * (idx + 0.5)
            b_usd = base_notional * lvl_mult * (1.0 + bias)
            a_usd = base_notional * lvl_mult * (1.0 - bias)
            syn_bids.append([b_px, b_usd / b_px])
            syn_asks.append([a_px, a_usd / a_px])
        source_label = (
            "OFFLINE_SYNTHETIC"
            if self.offline_mode
            else ("MARKET_QUOTE_BOOK" if not spec.has_orderbook else "SYNTHETIC_FALLBACK")
        )
        return _pack_book(syn_bids, syn_asks, source=source_label)

    @staticmethod
    def _fetch_binance_1s_klines(symbol: str, limit: int = 300) -> list[list[Any]]:
        """Fetch ultra-fast 1s Spot candles from Binance public REST or Vision mirror."""
        clean_sym = symbol.upper().replace("/", "").replace("-", "")
        req_limit = max(60, min(1000, int(limit or 300)))
        for host in ("https://data-api.binance.vision", "https://api.binance.com"):
            try:
                with httpx.Client(timeout=8.0) as http:
                    resp = http.get(
                        f"{host}/api/v3/klines",
                        params={"symbol": clean_sym, "interval": "1s", "limit": req_limit},
                    )
                    if resp.status_code == 200:
                        raw = resp.json()
                        if isinstance(raw, list) and raw:
                            return [
                                [int(k[0]), float(k[1]), float(k[2]), float(k[3]), float(k[4]), float(k[5])]
                                for k in raw
                                if isinstance(k, list) and len(k) >= 6
                            ]
            except Exception as exc:  # noqa: BLE001
                logger.debug("Binance 1s fetch failed from %s for %s: %s", host, symbol, exc)
        return []

    def fetch_recent_trades(self, symbol: str, limit: int = 40) -> list[dict[str, Any]]:
        """Fetch recent public market executions (Time & Sales) via CCXT or deterministic fallback."""
        spec = resolve_instrument(symbol)
        sym = spec.symbol
        n = max(5, min(60, int(limit or 40)))
        if not self.offline_mode and spec.provider == "ccxt":
            for ex_id in self._exchange_order():
                try:
                    client = self._get_client(ex_id)
                    if hasattr(client, "fetch_trades"):
                        raw = client.fetch_trades(sym, limit=n)
                        if raw:
                            out: list[dict[str, Any]] = []
                            for t in reversed(raw[-n:]):
                                ts_ms = int(t.get("timestamp") or int(time.time() * 1000))
                                px = float(t.get("price") or 0.0)
                                qty = float(t.get("amount") or 0.0)
                                if px <= 0 or qty <= 0:
                                    continue
                                side_u = "SELL" if str(t.get("side") or "buy").lower() == "sell" else "BUY"
                                t_str = datetime.fromtimestamp(ts_ms / 1000.0, tz=timezone.utc).strftime("%H:%M:%S")
                                out.append(
                                    {
                                        "id": str(t.get("id") or ts_ms),
                                        "symbol": sym,
                                        "price": round(px, 6),
                                        "qty": round(qty, 6),
                                        "usd": round(px * qty, 2),
                                        "side": side_u,
                                        "ts_ms": ts_ms,
                                        "time_str": t_str,
                                        "is_synthetic": False,
                                    }
                                )
                            if out:
                                return out
                except Exception as exc:  # noqa: BLE001
                    logger.debug("fetch_trades failed on %s for %s: %s", ex_id, sym, exc)

        # Fallback recent tape anchored to latest price
        try:
            ref_px = self.fetch_ticker_price(sym)
        except Exception:  # noqa: BLE001
            ref_px = spec.base_synthetic_price
        rng = np.random.default_rng(int(time.time() // 5) + sum(ord(c) for c in sym))
        now_ms = int(time.time() * 1000)
        out_syn: list[dict[str, Any]] = []
        base_qty = max(0.001, (320.0 if "BTC" in sym else 180.0) / max(ref_px, 1e-6))
        for idx in range(min(n, 20)):
            ts_ms = now_ms - idx * 2400
            px = max(1e-6, ref_px * (1.0 + float(rng.normal(0.0, 0.00025))))
            qty = max(0.0001, base_qty * float(rng.uniform(0.25, 2.8)))
            side_u = "BUY" if float(rng.random()) >= 0.48 else "SELL"
            t_str = datetime.fromtimestamp(ts_ms / 1000.0, tz=timezone.utc).strftime("%H:%M:%S")
            out_syn.append(
                {
                    "id": f"syn_{ts_ms}_{idx}",
                    "symbol": sym,
                    "price": round(px, 6),
                    "qty": round(qty, 6),
                    "usd": round(px * qty, 2),
                    "side": side_u,
                    "ts_ms": ts_ms,
                    "time_str": t_str,
                    "is_synthetic": True,
                }
            )
        return out_syn

    def fetch_ticker_stats(self, symbol: str) -> dict[str, Any]:
        """Return 24h market stats (high, low, volume USD, change %) for pro ticker bar."""
        spec = resolve_instrument(symbol)
        sym = spec.symbol
        if not self.offline_mode and spec.provider == "ccxt":
            for ex_id in self._exchange_order():
                try:
                    t = self._get_client(ex_id).fetch_ticker(sym)
                    last_px = float(t.get("last") or t.get("close") or 0.0)
                    high_px = float(t.get("high") or last_px)
                    low_px = float(t.get("low") or last_px)
                    q_vol = float(t.get("quoteVolume") or 0.0)
                    if q_vol <= 0 and t.get("baseVolume") and last_px > 0:
                        q_vol = float(t["baseVolume"]) * last_px
                    chg = t.get("percentage")
                    return {
                        "symbol": sym,
                        "last": round(last_px, 6),
                        "high_24h": round(high_px, 6),
                        "low_24h": round(low_px, 6),
                        "volume_24h_usd": round(q_vol, 2),
                        "change_24h_pct": round(float(chg), 2) if chg is not None else None,
                    }
                except Exception:  # noqa: BLE001
                    continue
        cached = self.db.get_ohlcv(self._cache_source_key(sym), sym, "1h", limit=24)
        if cached:
            last_c = float(cached[-1]["close"])
            first_o = float(cached[0]["open"])
            hi = max(float(r["high"]) for r in cached)
            lo = min(float(r["low"]) for r in cached)
            vol_u = sum(float(r["volume"]) * float(r["close"]) for r in cached)
            chg = ((last_c - first_o) / first_o * 100.0) if first_o > 0 else 0.0
            return {
                "symbol": sym,
                "last": round(last_c, 6),
                "high_24h": round(hi, 6),
                "low_24h": round(lo, 6),
                "volume_24h_usd": round(vol_u, 2),
                "change_24h_pct": round(chg, 2),
            }
        px = spec.base_synthetic_price
        return {
            "symbol": sym,
            "last": px,
            "high_24h": round(px * 1.015, 6),
            "low_24h": round(px * 0.985, 6),
            "volume_24h_usd": 0.0,
            "change_24h_pct": 0.0,
        }

    @staticmethod
    def _rows_to_df(rows: list[dict[str, Any]]) -> pd.DataFrame:
        df = pd.DataFrame(rows)
        df = df.drop_duplicates(subset=["timestamp"]).sort_values("timestamp").reset_index(drop=True)
        for col in ("open", "high", "low", "close", "volume"):
            df[col] = df[col].astype(float)
        df["timestamp"] = df["timestamp"].astype(np.int64)
        return df
