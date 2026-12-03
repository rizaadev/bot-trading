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

    @staticmethod
    def _rows_to_df(rows: list[dict[str, Any]]) -> pd.DataFrame:
        df = pd.DataFrame(rows)
        df = df.drop_duplicates(subset=["timestamp"]).sort_values("timestamp").reset_index(drop=True)
        for col in ("open", "high", "low", "close", "volume"):
            df[col] = df[col].astype(float)
        df["timestamp"] = df["timestamp"].astype(np.int64)
        return df
