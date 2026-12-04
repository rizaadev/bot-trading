"""Public derivatives & sentiment data service: Funding Rate, Open Interest, and Fear & Greed Index."""

from __future__ import annotations

import logging
import threading
import time
from typing import Any

import httpx
import numpy as np
import pandas as pd

from bot.data.instruments import resolve_instrument
from bot.data.market_data import TIMEFRAME_MS
from bot.database import Database

logger = logging.getLogger(__name__)

BINANCE_FAPI = "https://fapi.binance.com"
OKX_API = "https://www.okx.com"
FNG_API = "https://api.alternative.me/fng/"

OI_PERIOD_MAP: dict[str, str] = {
    "5m": "5m",
    "15m": "15m",
    "30m": "30m",
    "1h": "1h",
    "2h": "2h",
    "4h": "4h",
    "1d": "1d",
}


def _to_binance_perp_symbol(symbol: str) -> str:
    clean = symbol.split(":", 1)[0]
    return clean.upper().replace("/", "").replace("-", "").replace("_", "")


def _to_okx_swap_inst(symbol: str) -> str:
    base = symbol.split(":", 1)[0].split("/", 1)[0].upper().strip()
    return f"{base}-USDT-SWAP"


def _classify_fng(value: float) -> str:
    if value <= 24:
        return "Extreme Fear"
    if value <= 44:
        return "Fear"
    if value <= 55:
        return "Neutral"
    if value <= 75:
        return "Greed"
    return "Extreme Greed"


def merge_derivatives_causal(
    ohlcv_df: pd.DataFrame,
    funding_df: pd.DataFrame | None = None,
    oi_df: pd.DataFrame | None = None,
    fng_df: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """Strictly causal backward merge_asof aligning derivatives/sentiment to OHLCV timestamps."""
    out = ohlcv_df.copy().sort_values("timestamp").reset_index(drop=True)
    out["timestamp"] = out["timestamp"].astype(np.int64)

    def _asof_merge(base: pd.DataFrame, src: pd.DataFrame | None, col_name: str, default_val: float) -> pd.DataFrame:
        if col_name in base.columns:
            base = base.drop(columns=[col_name])
        if src is None or src.empty:
            base[col_name] = default_val
            return base
        right = (
            src[["timestamp", "value"]]
            .dropna()
            .drop_duplicates(subset=["timestamp"])
            .sort_values("timestamp")
            .rename(columns={"value": col_name})
        )
        right["timestamp"] = right["timestamp"].astype(np.int64)
        right[col_name] = right[col_name].astype(float)
        merged = pd.merge_asof(base, right, on="timestamp", direction="backward")
        # Never backfill (which would leak future values); fill leading NaNs with neutral default
        merged[col_name] = merged[col_name].fillna(default_val)
        return merged

    out = _asof_merge(out, funding_df, "funding_rate", 0.0)
    out = _asof_merge(out, oi_df, "open_interest", np.nan)
    out = _asof_merge(out, fng_df, "fear_greed", 50.0)
    return out


class DerivativesDataService:
    """Fetches, caches, and causally aligns Funding Rate, Open Interest, and Fear & Greed."""

    def __init__(self, db: Database, offline_mode: bool = False, cache_ttl_sec: int = 300) -> None:
        self.db = db
        self.offline_mode = offline_mode
        self.cache_ttl_sec = cache_ttl_sec
        self._lock = threading.RLock()
        self._live_cache: dict[str, tuple[float, dict[str, Any]]] = {}
        self._fng_fetched_at: float = 0.0
        self._fng_fetched_limit: int = 0

    def fetch_funding_history(self, symbol: str, limit: int = 500) -> pd.DataFrame:
        sym = symbol.upper()
        if self.offline_mode or not resolve_instrument(sym).has_derivatives:
            return pd.DataFrame(columns=["timestamp", "value"])

        cached = self.db.get_derivatives(sym, "funding_rate", limit=limit)
        now_ms = int(time.time() * 1000)
        if cached and len(cached) >= min(limit, 100) and (now_ms - int(cached[-1]["timestamp"])) < 28_800_000:
            return pd.DataFrame(cached)

        perp = _to_binance_perp_symbol(sym)
        try:
            with httpx.Client(timeout=8.0) as client:
                resp = client.get(
                    f"{BINANCE_FAPI}/fapi/v1/fundingRate",
                    params={"symbol": perp, "limit": min(limit, 1000)},
                )
                resp.raise_for_status()
                data = resp.json()
            rows = [
                (int(item["fundingTime"]), float(item["fundingRate"]))
                for item in data
                if "fundingTime" in item and "fundingRate" in item
            ]
            if rows:
                self.db.upsert_derivatives(sym, "funding_rate", rows)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Binance funding rate fetch failed for %s: %s", sym, exc)
            try:
                inst_id = _to_okx_swap_inst(sym)
                with httpx.Client(timeout=8.0) as client:
                    r_okx = client.get(
                        f"{OKX_API}/api/v5/public/funding-rate-history",
                        params={"instId": inst_id, "limit": min(limit, 100)},
                    )
                    if r_okx.status_code == 200:
                        rows = [
                            (int(it["fundingTime"]), float(it["fundingRate"]))
                            for it in (r_okx.json().get("data") or [])
                            if "fundingTime" in it and "fundingRate" in it
                        ]
                        if rows:
                            self.db.upsert_derivatives(sym, "funding_rate", rows)
            except Exception as okx_exc:  # noqa: BLE001
                logger.warning("OKX funding fallback failed for %s: %s", sym, okx_exc)

        merged = self.db.get_derivatives(sym, "funding_rate", limit=limit)
        return pd.DataFrame(merged) if merged else pd.DataFrame(columns=["timestamp", "value"])

    def fetch_open_interest_history(
        self, symbol: str, timeframe: str = "1h", limit: int = 500
    ) -> pd.DataFrame:
        sym = symbol.upper()
        period = OI_PERIOD_MAP.get(timeframe, "1h")
        metric = f"oi_{period}"
        if self.offline_mode or not resolve_instrument(sym).has_derivatives:
            return pd.DataFrame(columns=["timestamp", "value"])

        cached = self.db.get_derivatives(sym, metric, limit=limit)
        now_ms = int(time.time() * 1000)
        step_ms = TIMEFRAME_MS.get(period, 3_600_000)
        if cached and len(cached) >= min(limit, 200) and (now_ms - int(cached[-1]["timestamp"])) < step_ms:
            return pd.DataFrame(cached)

        perp = _to_binance_perp_symbol(sym)
        rows: list[tuple[int, float]] = []
        try:
            with httpx.Client(timeout=8.0) as client:
                resp = client.get(
                    f"{BINANCE_FAPI}/futures/data/openInterestHist",
                    params={"symbol": perp, "period": period, "limit": min(limit, 500)},
                )
                resp.raise_for_status()
                data = resp.json()
            rows = [
                (int(item["timestamp"]), float(item["sumOpenInterestValue"]))
                for item in data
                if "timestamp" in item and "sumOpenInterestValue" in item
            ]
        except Exception as exc:  # noqa: BLE001
            logger.warning("Open interest fetch failed for %s (%s): %s", sym, period, exc)

        if not rows:
            try:
                ccy = sym.split("/")[0].split(":")[0].upper().strip()
                okx_period = {"5m": "15m", "15m": "15m", "30m": "15m", "1h": "1H", "2h": "1H", "4h": "4H", "1d": "1D"}.get(
                    period, "1H"
                )
                with httpx.Client(timeout=8.0) as client:
                    resp = client.get(
                        f"{OKX_API}/api/v5/rubik/stat/contracts/open-interest-volume",
                        params={"ccy": ccy, "period": okx_period},
                    )
                    resp.raise_for_status()
                    payload = resp.json()
                raw_rows = payload.get("data") or []
                rows = [
                    (int(item[0]), float(item[1]))
                    for item in raw_rows
                    if isinstance(item, (list, tuple)) and len(item) >= 2
                ]
            except Exception as okx_exc:  # noqa: BLE001
                logger.warning("OKX open interest fallback failed for %s (%s): %s", sym, period, okx_exc)

        if rows:
            self.db.upsert_derivatives(sym, metric, rows)

        merged = self.db.get_derivatives(sym, metric, limit=limit)
        return pd.DataFrame(merged) if merged else pd.DataFrame(columns=["timestamp", "value"])

    def fetch_fear_greed_history(self, limit: int = 180) -> pd.DataFrame:
        if self.offline_mode:
            return pd.DataFrame(columns=["timestamp", "value"])

        now = time.time()
        with self._lock:
            cached = self.db.get_derivatives("GLOBAL", "fng", limit=limit)
            if (
                cached
                and (now - self._fng_fetched_at) < 3600
                and (len(cached) >= min(limit, 180) or self._fng_fetched_limit >= limit)
            ):
                return pd.DataFrame(cached)

        try:
            with httpx.Client(timeout=8.0) as client:
                resp = client.get(FNG_API, params={"limit": min(limit, 365)})
                resp.raise_for_status()
                payload = resp.json()
            rows = [
                (int(item["timestamp"]) * 1000, float(item["value"]))
                for item in payload.get("data", [])
                if "timestamp" in item and "value" in item
            ]
            if rows:
                self.db.upsert_derivatives("GLOBAL", "fng", rows)
                with self._lock:
                    self._fng_fetched_at = now
                    self._fng_fetched_limit = max(self._fng_fetched_limit, int(limit))
        except Exception as exc:  # noqa: BLE001
            logger.warning("Fear & Greed fetch failed: %s", exc)

        merged = self.db.get_derivatives("GLOBAL", "fng", limit=limit)
        return pd.DataFrame(merged) if merged else pd.DataFrame(columns=["timestamp", "value"])

    def enrich_ohlcv(
        self,
        ohlcv_df: pd.DataFrame,
        symbol: str,
        timeframe: str = "1h",
        enabled: bool = True,
    ) -> pd.DataFrame:
        """Merge Funding Rate, Open Interest, and Fear & Greed causally into OHLCV."""
        if not enabled or not resolve_instrument(symbol).has_derivatives:
            return merge_derivatives_causal(ohlcv_df, None, None, None)

        if self.offline_mode:
            return self._enrich_synthetic_offline(ohlcv_df, symbol)

        funding_df = self.fetch_funding_history(symbol, limit=500)
        oi_df = self.fetch_open_interest_history(symbol, timeframe=timeframe, limit=500)
        fng_df = self.fetch_fear_greed_history(limit=180)
        return merge_derivatives_causal(ohlcv_df, funding_df, oi_df, fng_df)

    def fetch_live_snapshot(self, symbol: str, timeframe: str = "1h") -> dict[str, Any]:
        """Return live Funding Rate, Basis %, Open Interest USD, and Fear & Greed snapshot."""
        sym = symbol.upper()
        now = time.time()
        with self._lock:
            cached_entry = self._live_cache.get(sym)
            if cached_entry is not None:
                c_ts, c_snap = cached_entry
                ttl = 30.0 if c_snap.get("source") == "DEGRADED_FALLBACK" else self.cache_ttl_sec
                if (now - c_ts) < ttl:
                    return c_snap

        if not resolve_instrument(sym).has_derivatives:
            snap = {
                "symbol": sym,
                "funding_rate": 0.0,
                "funding_rate_pct": 0.0,
                "funding_rate_bps": 0.0,
                "basis_pct": 0.0,
                "open_interest_usd": 0.0,
                "oi_change_24h": 0.0,
                "oi_change_24h_pct": 0.0,
                "fear_greed_index": 50,
                "fear_greed_value": 50,
                "fear_greed_label": "Neutral",
                "source": "NON_CRYPTO_NEUTRAL",
            }
            with self._lock:
                self._live_cache[sym] = (now, snap)
            return snap

        if self.offline_mode:
            snap = {
                "symbol": sym,
                "funding_rate": 0.0001,
                "funding_rate_pct": 0.01,
                "funding_rate_bps": 1.0,
                "basis_pct": 0.02,
                "open_interest_usd": 1_250_000_000.0,
                "oi_change_24h": 0.0185,
                "oi_change_24h_pct": 1.85,
                "fear_greed_index": 52,
                "fear_greed_value": 52,
                "fear_greed_label": "Neutral",
                "source": "OFFLINE_SYNTHETIC",
            }
            with self._lock:
                self._live_cache[sym] = (now, snap)
            return snap

        funding_pct = 0.0
        basis_pct = 0.0
        oi_usd = 0.0
        oi_change_24h = 0.0
        fng_val = 50
        fng_label = "Neutral"
        perp = _to_binance_perp_symbol(sym)
        live_ok = False

        try:
            with httpx.Client(timeout=6.0) as client:
                prem = client.get(f"{BINANCE_FAPI}/fapi/v1/premiumIndex", params={"symbol": perp})
                if prem.status_code == 200:
                    p = prem.json()
                    funding_pct = float(p.get("lastFundingRate", 0.0)) * 100.0
                    mark = float(p.get("markPrice", 0.0))
                    idx = float(p.get("indexPrice", 0.0))
                    if idx > 0:
                        basis_pct = (mark - idx) / idx * 100.0
                    live_ok = True
                else:
                    logger.warning("Binance premiumIndex HTTP %s for %s", prem.status_code, sym)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Live premiumIndex failed for %s: %s", sym, exc)

        if not live_ok:
            try:
                inst_id = _to_okx_swap_inst(sym)
                with httpx.Client(timeout=6.0) as client:
                    r_okx = client.get(f"{OKX_API}/api/v5/public/funding-rate", params={"instId": inst_id})
                    if r_okx.status_code == 200:
                        rows = r_okx.json().get("data") or []
                        if rows:
                            funding_pct = float(rows[0].get("fundingRate", 0.0)) * 100.0
                            live_ok = True
            except Exception as exc:  # noqa: BLE001
                logger.warning("OKX live funding fallback failed for %s: %s", sym, exc)

        oi_df = self.fetch_open_interest_history(sym, timeframe="1h", limit=48)
        if not oi_df.empty:
            oi_usd = float(oi_df["value"].iloc[-1])
            if len(oi_df) >= 25 and float(oi_df["value"].iloc[-25]) > 0:
                oi_change_24h = (oi_usd / float(oi_df["value"].iloc[-25]) - 1.0) * 100.0
            live_ok = True

        fng_df = self.fetch_fear_greed_history(limit=10)
        if not fng_df.empty:
            fng_val = int(round(float(fng_df["value"].iloc[-1])))
            fng_label = _classify_fng(fng_val)

        snap = {
            "symbol": sym,
            "funding_rate": round(funding_pct / 100.0, 6),
            "funding_rate_pct": round(funding_pct, 4),
            "funding_rate_bps": round(funding_pct * 100.0, 2),
            "basis_pct": round(basis_pct, 4),
            "open_interest_usd": round(oi_usd, 2),
            "oi_change_24h": round(oi_change_24h / 100.0, 4),
            "oi_change_24h_pct": round(oi_change_24h, 2),
            "fear_greed_index": fng_val,
            "fear_greed_value": fng_val,
            "fear_greed_label": fng_label,
            "source": "LIVE_PUBLIC_API" if live_ok else "DEGRADED_FALLBACK",
        }
        with self._lock:
            self._live_cache[sym] = (now, snap)
        return snap

    @staticmethod
    def _enrich_synthetic_offline(ohlcv_df: pd.DataFrame, symbol: str) -> pd.DataFrame:
        """Create deterministic causal synthetic derivatives features for offline tests."""
        out = ohlcv_df.copy().sort_values("timestamp").reset_index(drop=True)
        ret_6 = out["close"].pct_change(6).fillna(0.0)
        ret_24 = out["close"].pct_change(24).fillna(0.0)
        out["funding_rate"] = np.clip(0.0001 + 0.004 * ret_6, -0.0015, 0.0015)
        out["open_interest"] = (1e9 * (1.0 + 0.4 * ret_24.rolling(12, min_periods=1).mean().fillna(0.0))).clip(lower=1e8)
        out["fear_greed"] = np.clip(50.0 + 250.0 * ret_24.rolling(12, min_periods=1).mean().fillna(0.0), 5.0, 95.0)
        return out
