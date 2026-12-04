"""Public crypto market data provider powered by CCXT with SQLite caching."""

from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from typing import Any

import ccxt
import numpy as np
import pandas as pd

from bot.database import Database

logger = logging.getLogger(__name__)

TIMEFRAME_MS: dict[str, int] = {
    "1m": 60_000,
    "5m": 300_000,
    "15m": 900_000,
    "30m": 1_800_000,
    "1h": 3_600_000,
    "2h": 7_200_000,
    "4h": 14_400_000,
    "1d": 86_400_000,
}

FALLBACK_EXCHANGES = ("binance", "bybit", "okx", "kucoin")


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
        """Fetch historical OHLCV candles with pagination and SQLite caching."""
        symbol = symbol.upper().strip()
        step_ms = TIMEFRAME_MS.get(timeframe, 3_600_000)

        if self.offline_mode:
            cached = self.db.get_ohlcv(self.exchange_id, symbol, timeframe, limit=limit)
            if len(cached) >= min(limit, 300):
                return pd.DataFrame(cached)
            seed = sum(ord(ch) for ch in f"{symbol}:{timeframe}")
            base = 65000.0 if "BTC" in symbol else (3200.0 if "ETH" in symbol else 160.0)
            df = generate_synthetic_ohlcv(bars=limit, start_price=base, timeframe=timeframe, seed=seed)
            rows = [
                (int(r.timestamp), r.open, r.high, r.low, r.close, r.volume)
                for r in df.itertuples(index=False)
            ]
            self.db.upsert_ohlcv(self.exchange_id, symbol, timeframe, rows)
            return df

        cached_rows = (
            self.db.get_ohlcv(self.exchange_id, symbol, timeframe, limit=limit) if use_cache else []
        )
        now_ms = int(time.time() * 1000)

        if (
            use_cache
            and not force_refresh
            and len(cached_rows) >= limit
            and (now_ms - int(cached_rows[-1]["timestamp"])) < step_ms
        ):
            return self._rows_to_df(cached_rows[-limit:])

        # Determine how far back to pull from exchange
        fetched_rows: list[list[Any]] = []
        last_error: Exception | None = None

        for ex_id in self._exchange_order():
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
                    cursor = since
                    for _ in range(12):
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
                    self.db.upsert_ohlcv(self.exchange_id, symbol, timeframe, clean_tuples)
                    break
            except Exception as exc:  # noqa: BLE001
                last_error = exc
                logger.warning("Exchange %s failed fetching %s %s: %s", ex_id, symbol, timeframe, exc)

        merged = self.db.get_ohlcv(self.exchange_id, symbol, timeframe, limit=limit)
        if merged:
            return self._rows_to_df(merged)

        if last_error:
            logger.error("All exchanges failed for %s (%s). Last error: %s", symbol, timeframe, last_error)
            raise RuntimeError(f"Gagal mengambil data pasar {symbol}: {last_error}") from last_error

        raise RuntimeError(f"Data OHLCV kosong untuk {symbol} ({timeframe}).")

    def fetch_ticker_price(self, symbol: str) -> float:
        """Fetch live last price from public exchange ticker."""
        symbol = symbol.upper().strip()
        if self.offline_mode:
            cached = self.db.get_ohlcv(self.exchange_id, symbol, "1h", limit=1)
            if cached:
                return float(cached[-1]["close"])
            return 65000.0 if "BTC" in symbol else (3200.0 if "ETH" in symbol else 160.0)

        for ex_id in self._exchange_order():
            try:
                client = self._get_client(ex_id)
                ticker = client.fetch_ticker(symbol)
                price = ticker.get("last") or ticker.get("close") or ticker.get("ask") or ticker.get("bid")
                if price and float(price) > 0:
                    return float(price)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Ticker failed on %s for %s: %s", ex_id, symbol, exc)

        cached = self.db.get_ohlcv(self.exchange_id, symbol, "1h", limit=1)
        if cached:
            return float(cached[-1]["close"])
        raise RuntimeError(f"Tidak bisa mengambil harga live untuk {symbol}.")

    def fetch_order_book(self, symbol: str, depth: int = 10) -> dict[str, Any]:
        """Fetch top-N order book depth, spread, and Order Book Imbalance (OBI)."""
        sym = symbol.upper().strip()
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

        if not self.offline_mode:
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

        # Deterministic synthetic order book anchored to latest cached/live price (offline or fallback)
        try:
            ref_price = self.fetch_ticker_price(sym)
        except Exception:  # noqa: BLE001
            ref_price = 65000.0 if "BTC" in sym else (3200.0 if "ETH" in sym else 160.0)
        cached = self.db.get_ohlcv(self.exchange_id, sym, "1h", limit=5)
        bias = 0.0
        if len(cached) >= 2:
            prev_c = float(cached[-2]["close"])
            last_c = float(cached[-1]["close"])
            if prev_c > 0:
                bias = max(-0.22, min(0.22, (last_c - prev_c) / prev_c * 8.0))

        base_step = max(ref_price * 0.00018, 1e-6)
        base_notional = 45_000.0 if "BTC" in sym else (28_000.0 if "ETH" in sym else 16_000.0)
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
        return _pack_book(syn_bids, syn_asks, source="SYNTHETIC_FALLBACK")

    @staticmethod
    def _rows_to_df(rows: list[dict[str, Any]]) -> pd.DataFrame:
        df = pd.DataFrame(rows)
        df = df.drop_duplicates(subset=["timestamp"]).sort_values("timestamp").reset_index(drop=True)
        for col in ("open", "high", "low", "close", "volume"):
            df[col] = df[col].astype(float)
        df["timestamp"] = df["timestamp"].astype(np.int64)
        return df
