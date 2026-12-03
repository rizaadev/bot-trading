"""Dynamic Coin Scanner v6.0: ranks top liquid USDT pairs by liquidity, momentum, and trend efficiency."""

from __future__ import annotations

import logging
import math
from datetime import datetime, timezone
from typing import Any

from bot.data.market_data import MarketDataService

logger = logging.getLogger(__name__)

EXCLUDED_BASES = {
    "USDT",
    "USDC",
    "FDUSD",
    "TUSD",
    "USDP",
    "DAI",
    "BUSD",
    "EUR",
    "EURI",
    "USD1",
    "USDE",
    "PYUSD",
    "RLUSD",
    "USTC",
    "PAXG",
    "WBTC",
    "BTTC",
}
LEVERAGED_SUFFIXES = ("UP", "DOWN", "BULL", "BEAR", "3L", "3S", "5L", "5S")

OFFLINE_SYNTHETIC_TICKERS: dict[str, dict[str, Any]] = {
    "BTC/USDT": {"last": 96500.0, "open": 93800.0, "high": 97200.0, "low": 93400.0, "percentage": 2.88, "quoteVolume": 1_850_000_000.0},
    "ETH/USDT": {"last": 3680.0, "open": 3510.0, "high": 3710.0, "low": 3490.0, "percentage": 4.84, "quoteVolume": 980_000_000.0},
    "SOL/USDT": {"last": 238.5, "open": 221.0, "high": 241.0, "low": 219.5, "percentage": 7.92, "quoteVolume": 690_000_000.0},
    "BNB/USDT": {"last": 685.0, "open": 672.0, "high": 692.0, "low": 668.0, "percentage": 1.93, "quoteVolume": 310_000_000.0},
    "XRP/USDT": {"last": 2.42, "open": 2.28, "high": 2.48, "low": 2.24, "percentage": 6.14, "quoteVolume": 820_000_000.0},
    "AVAX/USDT": {"last": 46.8, "open": 48.9, "high": 49.4, "low": 46.2, "percentage": -4.29, "quoteVolume": 185_000_000.0},
    "LINK/USDT": {"last": 24.6, "open": 23.4, "high": 25.0, "low": 23.1, "percentage": 5.13, "quoteVolume": 215_000_000.0},
    "SUI/USDT": {"last": 4.18, "open": 3.88, "high": 4.25, "low": 3.84, "percentage": 7.73, "quoteVolume": 360_000_000.0},
    "USDC/USDT": {"last": 1.0001, "open": 1.0000, "high": 1.0003, "low": 0.9998, "percentage": 0.01, "quoteVolume": 900_000_000.0},
}


class DynamicPairScanner:
    """Scans liquid */USDT pairs to surface top momentum/trend opportunities."""

    def __init__(
        self,
        market_data: MarketDataService,
        min_volume_usd: float = 25_000_000.0,
        top_n: int = 4,
    ) -> None:
        self.market_data = market_data
        self.min_volume_usd = float(min_volume_usd)
        self.top_n = max(1, int(top_n))

    @staticmethod
    def _is_eligible_spot_usdt(symbol: str) -> bool:
        if "/" not in symbol or ":" in symbol:
            return False
        base, quote = symbol.split("/", 1)
        if quote.upper() != "USDT":
            return False
        base_u = base.upper()
        if base_u in EXCLUDED_BASES:
            return False
        if any(base_u.endswith(suf) and len(base_u) > len(suf) for suf in LEVERAGED_SUFFIXES):
            return False
        return True

    @staticmethod
    def _score_candidate(
        quote_volume: float,
        change_pct: float,
        last: float,
        open_px: float,
        high_px: float,
        low_px: float,
        min_vol_usd: float,
    ) -> tuple[float, float]:
        # Liquidity score [0..1]: log10 scaling from min_vol_usd to $2B
        min_log = math.log10(max(min_vol_usd, 1_000_000.0))
        max_log = math.log10(2_000_000_000.0)
        vol_log = math.log10(max(quote_volume, min_vol_usd))
        denom = max(max_log - min_log, 0.5)
        liq_score = min(1.0, max(0.0, (vol_log - min_log) / denom))

        # Momentum sweet spot [0..1]: peaks around 3%–12%, penalizes flat (<0.5%) & blowoff spikes (>25%)
        abs_chg = abs(change_pct)
        if abs_chg <= 0.5:
            mom_score = abs_chg / 0.5 * 0.25
        elif abs_chg <= 3.0:
            mom_score = 0.25 + ((abs_chg - 0.5) / 2.5) * 0.55
        elif abs_chg <= 12.0:
            mom_score = 0.80 + ((abs_chg - 3.0) / 9.0) * 0.20
        else:
            mom_score = max(0.25, 1.0 - ((abs_chg - 12.0) / 20.0))

        # Directional trend efficiency [0..1]
        range_px = max(high_px - low_px, 0.0)
        if range_px > 0 and open_px > 0:
            efficiency = min(1.0, abs(last - open_px) / range_px)
        else:
            efficiency = min(1.0, abs_chg / 10.0)

        composite = (0.40 * liq_score + 0.35 * mom_score + 0.25 * efficiency) * 100.0
        return round(composite, 2), round(efficiency, 3)

    @staticmethod
    def merge_watchlist_safely(
        recommended: list[str],
        open_position_symbols: list[str],
        max_size: int = 6,
        always_include_btc: bool = True,
    ) -> list[str]:
        """Rotate watchlist without ever dropping symbols that currently hold open positions."""
        cap = max(len(open_position_symbols), max(1, int(max_size)))
        merged: list[str] = []
        for sym in open_position_symbols:
            clean = sym.strip().upper()
            if clean and clean not in merged:
                merged.append(clean)
        if always_include_btc and "BTC/USDT" not in merged and len(merged) < cap:
            merged.append("BTC/USDT")
        for sym in recommended:
            clean = sym.strip().upper()
            if clean and clean not in merged:
                if len(merged) >= cap:
                    break
                merged.append(clean)
        return merged or ["BTC/USDT", "ETH/USDT", "SOL/USDT"]

    def scan(
        self,
        top_n: int | None = None,
        min_volume_usd: float | None = None,
        injected_tickers: dict[str, dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Fetch market tickers and return scored top liquid/momentum candidates."""
        target_n = max(1, int(top_n or self.top_n))
        min_vol = float(min_volume_usd if min_volume_usd is not None else self.min_volume_usd)
        source_ex = self.market_data.exchange_id
        tickers: dict[str, dict[str, Any]] = {}

        if injected_tickers is not None:
            tickers = injected_tickers
            source_ex = "injected"
        elif self.market_data.offline_mode:
            tickers = OFFLINE_SYNTHETIC_TICKERS
            source_ex = "offline_synthetic"
        else:
            last_err: Exception | None = None
            for ex_id in self.market_data._exchange_order():
                try:
                    client = self.market_data._get_client(ex_id)
                    raw = client.fetch_tickers() or {}
                    if raw:
                        tickers = raw
                        source_ex = ex_id
                        break
                except Exception as exc:  # noqa: BLE001
                    last_err = exc
                    logger.warning("DynamicPairScanner failed fetch_tickers on %s: %s", ex_id, exc)
            if not tickers:
                if last_err:
                    raise RuntimeError(f"Dynamic Scanner gagal mengambil tickers: {last_err}") from last_err
                tickers = OFFLINE_SYNTHETIC_TICKERS
                source_ex = "fallback_synthetic"

        candidates: list[dict[str, Any]] = []
        scanned_count = 0
        for raw_sym, t in tickers.items():
            sym = str(raw_sym).upper().strip()
            if not self._is_eligible_spot_usdt(sym):
                continue
            scanned_count += 1
            if not isinstance(t, dict):
                continue
            last = float(t.get("last") or t.get("close") or 0.0)
            qvol = float(t.get("quoteVolume") or 0.0)
            if qvol <= 0 and t.get("baseVolume") and last > 0:
                qvol = float(t["baseVolume"]) * last
            if last <= 0 or qvol < min_vol:
                continue

            open_px = float(t.get("open") or 0.0)
            high_px = float(t.get("high") or last)
            low_px = float(t.get("low") or last)
            pct = t.get("percentage")
            if pct is None and open_px > 0:
                pct = ((last - open_px) / open_px) * 100.0
            change_pct = float(pct or 0.0)

            score, efficiency = self._score_candidate(
                quote_volume=qvol,
                change_pct=change_pct,
                last=last,
                open_px=open_px,
                high_px=high_px,
                low_px=low_px,
                min_vol_usd=min_vol,
            )
            bias = "BULLISH" if change_pct >= 1.0 else ("BEARISH" if change_pct <= -1.0 else "NEUTRAL")
            candidates.append(
                {
                    "symbol": sym,
                    "price": round(last, 6),
                    "change_24h_pct": round(change_pct, 2),
                    "quote_volume_usd": round(qvol, 2),
                    "trend_efficiency": efficiency,
                    "score": score,
                    "bias": bias,
                }
            )

        candidates.sort(key=lambda item: (item["score"], item["quote_volume_usd"]), reverse=True)
        top_candidates = candidates[:12]
        recommended = [c["symbol"] for c in candidates[:target_n]]

        return {
            "timestamp": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
            "exchange": source_ex,
            "scanned_count": scanned_count,
            "qualified_count": len(candidates),
            "min_volume_usd": min_vol,
            "top_n": target_n,
            "candidates": top_candidates,
            "recommended_watchlist": recommended,
        }
