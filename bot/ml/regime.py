"""Strictly causal market regime detector and multi-strategy adaptive signal blender."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd


@dataclass
class RegimeDecision:
    regime: str  # "TRENDING_UP" | "TRENDING_DOWN" | "SIDEWAYS" | "HIGH_VOLATILITY"
    active_strategy: str
    ml_prob: float
    trend_score: float
    mean_rev_score: float
    sub_strategy_score: float
    blended_prob: float
    effective_buy_threshold: float
    effective_sell_threshold: float
    regime_size_factor: float
    signal: str  # "BUY" | "SELL" | "HOLD"


def _sigmoid(x: float) -> float:
    return float(1.0 / (1.0 + np.exp(-np.clip(x, -12.0, 12.0))))


def _safe_float(row: Any, key: str, default: float) -> float:
    raw = row.get(key, default) if isinstance(row, dict) else getattr(row, key, default)
    if raw is None:
        return float(default)
    try:
        val = float(raw)
        return val if np.isfinite(val) else float(default)
    except (TypeError, ValueError):
        return float(default)


def detect_regime_from_row(row: Any) -> tuple[str, float, float]:
    """Return (regime, trend_score, mean_rev_score) purely from causal features at bar t."""
    atr_pct = _safe_float(row, "atr_pct", 0.015)
    bb_width = _safe_float(row, "bb_width", 0.04)
    adx_raw = _safe_float(row, "adx_14_raw", 20.0)
    ema_21 = _safe_float(row, "ema_21", 1.0)
    ema_50 = _safe_float(row, "ema_50", 1.0)
    ema_9_21 = _safe_float(row, "ema_9_21_diff", 0.0)
    ema_21_50 = _safe_float(row, "ema_21_50_diff", 0.0)
    macd_hist = _safe_float(row, "macd_hist_norm", 0.0)
    di_diff = _safe_float(row, "di_diff", 0.0)
    rsi_raw = _safe_float(row, "rsi_14_raw", 50.0)
    bb_pct_b = _safe_float(row, "bb_pct_b", 0.5)
    stoch_k = _safe_float(row, "stoch_k", 0.5)

    if atr_pct >= 0.035 or bb_width >= 0.14:
        regime = "HIGH_VOLATILITY"
    elif adx_raw >= 22.0 and ema_21 > ema_50:
        regime = "TRENDING_UP"
    elif adx_raw >= 22.0 and ema_21 < ema_50:
        regime = "TRENDING_DOWN"
    else:
        regime = "SIDEWAYS"

    # Classical Trend-Following sub-strategy probability [0, 1]
    trend_logit = (
        60.0 * (0.0 if np.isnan(ema_9_21) else ema_9_21)
        + 40.0 * (0.0 if np.isnan(ema_21_50) else ema_21_50)
        + 250.0 * (0.0 if np.isnan(macd_hist) else macd_hist)
        + 2.5 * (0.0 if np.isnan(di_diff) else di_diff)
    )
    trend_score = _sigmoid(trend_logit)

    # Classical Mean-Reversion sub-strategy probability [0, 1] (bullish when oversold)
    rsi_edge = (50.0 - rsi_raw) / 18.0
    bb_edge = (0.5 - bb_pct_b) * 1.8
    stoch_edge = (0.5 - stoch_k) * 1.2
    mean_rev_score = _sigmoid(0.55 * rsi_edge + 0.30 * bb_edge + 0.15 * stoch_edge)

    return regime, round(trend_score, 4), round(mean_rev_score, 4)


def blend_signal_with_regime(
    ml_prob: float,
    row: Any,
    base_buy_threshold: float = 0.56,
    base_sell_threshold: float = 0.42,
    enable_regime_switching: bool = True,
) -> RegimeDecision:
    """Adaptively blend ML Ensemble probability with regime-specific classical strategy."""
    regime, trend_score, mean_rev_score = detect_regime_from_row(row)
    raw_p = 0.5 if ml_prob is None else float(ml_prob)
    ml_p = float(np.clip(raw_p if np.isfinite(raw_p) else 0.5, 0.0, 1.0))

    if not enable_regime_switching:
        signal = (
            "BUY"
            if ml_p >= base_buy_threshold
            else ("SELL" if ml_p <= base_sell_threshold else "HOLD")
        )
        return RegimeDecision(
            regime=regime,
            active_strategy="ML_ENSEMBLE_ONLY",
            ml_prob=round(ml_p, 4),
            trend_score=trend_score,
            mean_rev_score=mean_rev_score,
            sub_strategy_score=round(ml_p, 4),
            blended_prob=round(ml_p, 4),
            effective_buy_threshold=round(base_buy_threshold, 4),
            effective_sell_threshold=round(base_sell_threshold, 4),
            regime_size_factor=1.0,
            signal=signal,
        )

    if regime == "TRENDING_UP":
        active_strategy = "TREND_FOLLOWING"
        sub_score = trend_score
        blended = 0.65 * ml_p + 0.35 * trend_score
        eff_buy = max(0.51, base_buy_threshold - 0.01)
        eff_sell = max(0.20, base_sell_threshold - 0.03)
        size_factor = 1.0
    elif regime == "SIDEWAYS":
        active_strategy = "MEAN_REVERSION"
        sub_score = mean_rev_score
        blended = 0.60 * ml_p + 0.40 * mean_rev_score
        eff_buy = base_buy_threshold
        eff_sell = base_sell_threshold
        size_factor = 0.85
    elif regime == "TRENDING_DOWN":
        active_strategy = "DEFENSIVE_COUNTERTREND"
        sub_score = mean_rev_score
        blended = 0.75 * ml_p + 0.25 * mean_rev_score
        eff_buy = min(0.85, base_buy_threshold + 0.05)
        eff_sell = min(0.49, base_sell_threshold + 0.03)
        size_factor = 0.60
    else:  # HIGH_VOLATILITY
        active_strategy = "VOLATILITY_SHIELD"
        sub_score = mean_rev_score
        blended = 0.80 * ml_p + 0.20 * mean_rev_score
        eff_buy = min(0.85, base_buy_threshold + 0.06)
        eff_sell = min(0.49, base_sell_threshold + 0.02)
        size_factor = 0.50

    blended = float(np.clip(blended, 0.0, 1.0))
    if blended >= eff_buy:
        signal = "BUY"
    elif blended <= eff_sell:
        signal = "SELL"
    else:
        signal = "HOLD"

    return RegimeDecision(
        regime=regime,
        active_strategy=active_strategy,
        ml_prob=round(ml_p, 4),
        trend_score=trend_score,
        mean_rev_score=mean_rev_score,
        sub_strategy_score=round(sub_score, 4),
        blended_prob=round(blended, 4),
        effective_buy_threshold=round(eff_buy, 4),
        effective_sell_threshold=round(eff_sell, 4),
        regime_size_factor=size_factor,
        signal=signal,
    )


def summarize_regime_distribution(featured_df: pd.DataFrame) -> dict[str, int]:
    """Count bars per regime across a dataframe for reporting."""
    counts = {"TRENDING_UP": 0, "TRENDING_DOWN": 0, "SIDEWAYS": 0, "HIGH_VOLATILITY": 0}
    for row in featured_df.itertuples(index=False):
        regime, _, _ = detect_regime_from_row(row)
        counts[regime] = counts.get(regime, 0) + 1
    return counts
