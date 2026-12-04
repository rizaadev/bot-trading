"""Strictly causal technical, derivatives, and sentiment features computed purely with pandas/numpy."""

from __future__ import annotations

import numpy as np
import pandas as pd

TECHNICAL_FEATURE_COLUMNS: list[str] = [
    "ret_1",
    "ret_3",
    "ret_6",
    "ret_12",
    "ret_24",
    "close_vs_ema_9",
    "close_vs_ema_21",
    "close_vs_ema_50",
    "close_vs_ema_200",
    "ema_9_21_diff",
    "ema_21_50_diff",
    "macd_norm",
    "macd_signal_norm",
    "macd_hist_norm",
    "rsi_14",
    "stoch_k",
    "stoch_d",
    "atr_pct",
    "bb_pct_b",
    "bb_width",
    "adx_14",
    "di_diff",
    "rolling_vol_20",
    "hl_range_pct",
    "body_pct",
    "vol_zscore_20",
    "obv_slope_10",
    "sin_hour",
    "cos_hour",
    "sin_dow",
    "cos_dow",
]

DERIVATIVES_FEATURE_COLUMNS: list[str] = [
    "funding_rate_bps",
    "oi_change_6",
    "oi_zscore_20",
    "fng_norm",
    "fng_change_24",
]

FEATURE_COLUMNS: list[str] = TECHNICAL_FEATURE_COLUMNS + DERIVATIVES_FEATURE_COLUMNS

ALPHA_MTF_FEATURE_COLUMNS: list[str] = [
    "mtf_4x_ret_12",
    "mtf_4x_ema_trend",
    "mtf_4x_rsi",
    "mtf_16x_ema_trend",
    "mtf_16x_dist",
    "vol_regime_ratio",
    "efficiency_ratio_14",
    "btc_ret_6",
    "btc_ret_24",
    "btc_rel_strength_12",
]

ALL_FEATURE_COLUMNS: list[str] = FEATURE_COLUMNS + ALPHA_MTF_FEATURE_COLUMNS

WARMUP_BARS = 60


def merge_btc_context_causal(
    ohlcv_df: pd.DataFrame, btc_df: pd.DataFrame | None
) -> pd.DataFrame:
    """Strictly causal backward merge_asof attaching BTC close context without lookahead."""
    out = ohlcv_df.copy().sort_values("timestamp").reset_index(drop=True)
    if btc_df is None or btc_df.empty or "close" not in btc_df.columns:
        return out
    if "btc_close" in out.columns:
        out = out.drop(columns=["btc_close"])
    right = (
        btc_df[["timestamp", "close"]]
        .dropna()
        .drop_duplicates(subset=["timestamp"])
        .sort_values("timestamp")
        .rename(columns={"close": "btc_close"})
    )
    out["timestamp"] = out["timestamp"].astype(np.int64)
    right["timestamp"] = right["timestamp"].astype(np.int64)
    right["btc_close"] = right["btc_close"].astype(float)
    merged = pd.merge_asof(out, right, on="timestamp", direction="backward")
    return merged


def _ema(series: pd.Series, span: int) -> pd.Series:
    return series.ewm(span=span, adjust=False).mean()


def _wilder_smooth(series: pd.Series, period: int) -> pd.Series:
    return series.ewm(alpha=1.0 / period, adjust=False).mean()


def compute_rsi(close: pd.Series, period: int = 14) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0.0)
    loss = (-delta).clip(lower=0.0)
    avg_gain = _wilder_smooth(gain.fillna(0.0), period)
    avg_loss = _wilder_smooth(loss.fillna(0.0), period)
    rs = avg_gain / avg_loss.replace(0.0, np.nan)
    raw_rsi = 100.0 - (100.0 / (1.0 + rs))
    pure_up = (avg_loss == 0.0) & (avg_gain > 0.0)
    flat = (avg_loss == 0.0) & (avg_gain == 0.0)
    rsi = pd.Series(
        np.where(pure_up, 100.0, np.where(flat, 50.0, raw_rsi)),
        index=close.index,
        dtype=float,
    )
    return rsi.fillna(50.0)


def compute_atr(high: pd.Series, low: pd.Series, close: pd.Series, period: int = 14) -> pd.Series:
    prev_close = close.shift(1)
    tr = pd.concat(
        [
            high - low,
            (high - prev_close).abs(),
            (low - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    return _wilder_smooth(tr.fillna(0.0), period)


def compute_adx(
    high: pd.Series, low: pd.Series, close: pd.Series, period: int = 14
) -> tuple[pd.Series, pd.Series, pd.Series]:
    up_move = high.diff()
    down_move = -low.diff()

    plus_dm = pd.Series(
        np.where((up_move > down_move) & (up_move > 0.0), up_move, 0.0),
        index=high.index,
    )
    minus_dm = pd.Series(
        np.where((down_move > up_move) & (down_move > 0.0), down_move, 0.0),
        index=high.index,
    )

    atr = compute_atr(high, low, close, period).replace(0.0, np.nan)
    plus_di = 100.0 * (_wilder_smooth(plus_dm, period) / atr)
    minus_di = 100.0 * (_wilder_smooth(minus_dm, period) / atr)
    dx = 100.0 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0.0, np.nan)
    adx = _wilder_smooth(dx.fillna(0.0), period)
    return adx.fillna(0.0), plus_di.fillna(0.0), minus_di.fillna(0.0)


def build_feature_frame(
    df: pd.DataFrame, btc_df: pd.DataFrame | None = None
) -> pd.DataFrame:
    """Compute strictly causal technical, derivatives, MTF & BTC alpha features from OHLCV."""
    required = {"timestamp", "open", "high", "low", "close", "volume"}
    missing = required - set(df.columns)
    if missing:
        raise ValueError(f"Missing OHLCV columns: {sorted(missing)}")

    out = merge_btc_context_causal(df, btc_df) if btc_df is not None else df.copy().sort_values("timestamp").reset_index(drop=True)
    open_ = out["open"].astype(float)
    high = out["high"].astype(float)
    low = out["low"].astype(float)
    close = out["close"].astype(float)
    volume = out["volume"].astype(float)
    safe_close = close.replace(0.0, np.nan)

    # Log returns
    for k in (1, 3, 6, 12, 24):
        out[f"ret_{k}"] = np.log(safe_close / safe_close.shift(k))

    # EMAs & stationary relative distances
    for span in (9, 21, 50, 200):
        ema_col = _ema(close, span)
        out[f"ema_{span}"] = ema_col
        out[f"close_vs_ema_{span}"] = (close - ema_col) / ema_col.replace(0.0, np.nan)

    out["ema_9_21_diff"] = (out["ema_9"] - out["ema_21"]) / out["ema_21"].replace(0.0, np.nan)
    out["ema_21_50_diff"] = (out["ema_21"] - out["ema_50"]) / out["ema_50"].replace(0.0, np.nan)

    # MACD normalized by price
    ema_12 = _ema(close, 12)
    ema_26 = _ema(close, 26)
    macd = ema_12 - ema_26
    macd_sig = _ema(macd, 9)
    macd_hist = macd - macd_sig
    out["macd_norm"] = macd / safe_close
    out["macd_signal_norm"] = macd_sig / safe_close
    out["macd_hist_norm"] = macd_hist / safe_close

    # Momentum oscillators
    out["rsi_14"] = compute_rsi(close, 14) / 100.0
    out["rsi_14_raw"] = out["rsi_14"] * 100.0

    low_14 = low.rolling(14, min_periods=14).min()
    high_14 = high.rolling(14, min_periods=14).max()
    stoch_denom = (high_14 - low_14)
    stoch_k = np.where(stoch_denom > 0.0, (close - low_14) / stoch_denom.replace(0.0, np.nan), 0.5)
    out["stoch_k"] = pd.Series(stoch_k, index=out.index, dtype=float).fillna(0.5).clip(0.0, 1.0)
    out["stoch_d"] = out["stoch_k"].rolling(3, min_periods=3).mean().fillna(0.5)

    # Volatility & Bollinger Bands
    out["atr_14"] = compute_atr(high, low, close, 14)
    out["atr_pct"] = out["atr_14"] / safe_close

    bb_mid = close.rolling(20, min_periods=20).mean()
    bb_std = close.rolling(20, min_periods=20).std(ddof=0)
    out["bb_upper"] = bb_mid + 2.0 * bb_std
    out["bb_lower"] = bb_mid - 2.0 * bb_std
    bb_span = out["bb_upper"] - out["bb_lower"]
    out["bb_pct_b"] = pd.Series(
        np.where(bb_span > 0.0, (close - out["bb_lower"]) / bb_span.replace(0.0, np.nan), 0.5),
        index=out.index,
        dtype=float,
    ).fillna(0.5)
    out["bb_width"] = pd.Series(
        np.where(bb_mid > 0.0, bb_span / bb_mid.replace(0.0, np.nan), 0.0),
        index=out.index,
        dtype=float,
    ).fillna(0.0)

    # Trend strength (ADX)
    adx, plus_di, minus_di = compute_adx(high, low, close, 14)
    out["adx_14"] = adx / 100.0
    out["adx_14_raw"] = adx
    out["di_diff"] = (plus_di - minus_di) / 100.0

    # Realized volatility & candle shape
    out["rolling_vol_20"] = out["ret_1"].rolling(20, min_periods=20).std(ddof=0)
    out["hl_range_pct"] = (high - low) / safe_close
    out["body_pct"] = (close - open_) / safe_close

    # Volume features
    vol_mean = volume.rolling(20, min_periods=20).mean()
    vol_std = volume.rolling(20, min_periods=20).std(ddof=0)
    out["vol_zscore_20"] = ((volume - vol_mean) / (vol_std + 1e-9)).clip(-5.0, 5.0)

    direction = np.sign(close.diff().fillna(0.0))
    obv = (direction * volume).cumsum()
    obv_scale = volume.rolling(20, min_periods=1).mean().fillna(0.0) * 10.0
    out["obv_slope_10"] = ((obv - obv.shift(10)) / (obv_scale + 1e-9)).fillna(0.0).clip(-10.0, 10.0)

    # Cyclical UTC time features
    dt = pd.to_datetime(out["timestamp"], unit="ms", utc=True)
    hour = dt.dt.hour.astype(float)
    dow = dt.dt.day_of_week.astype(float)
    out["sin_hour"] = np.sin(2.0 * np.pi * hour / 24.0)
    out["cos_hour"] = np.cos(2.0 * np.pi * hour / 24.0)
    out["sin_dow"] = np.sin(2.0 * np.pi * dow / 7.0)
    out["cos_dow"] = np.cos(2.0 * np.pi * dow / 7.0)

    # Strictly causal derivatives & sentiment features (neutral defaults if absent)
    if "funding_rate" in out.columns:
        fr = pd.to_numeric(out["funding_rate"], errors="coerce").fillna(0.0)
        out["funding_rate_bps"] = (fr * 10000.0).clip(-25.0, 25.0)
    else:
        out["funding_rate_bps"] = 0.0

    if "open_interest" in out.columns:
        oi = pd.to_numeric(out["open_interest"], errors="coerce").replace(0.0, np.nan)
        oi_prev = oi.shift(6)
        out["oi_change_6"] = np.log(oi / oi_prev).replace([np.inf, -np.inf], np.nan).fillna(0.0).clip(-0.5, 0.5)
        oi_mean = oi.rolling(20, min_periods=5).mean()
        oi_std = oi.rolling(20, min_periods=5).std(ddof=0)
        out["oi_zscore_20"] = (((oi - oi_mean) / (oi_std + 1e-9)).fillna(0.0)).clip(-5.0, 5.0)
    else:
        out["oi_change_6"] = 0.0
        out["oi_zscore_20"] = 0.0

    if "fear_greed" in out.columns:
        fng = pd.to_numeric(out["fear_greed"], errors="coerce").fillna(50.0).clip(0.0, 100.0)
        out["fng_norm"] = fng / 100.0
        out["fng_change_24"] = ((fng - fng.shift(24).fillna(fng)) / 100.0).clip(-1.0, 1.0)
    else:
        out["fng_norm"] = 0.5
        out["fng_change_24"] = 0.0

    # Strictly causal Multi-Timeframe (4x / 16x proxy) & Cross-Asset BTC Alpha Features
    out["mtf_4x_ret_12"] = (
        np.log(safe_close / safe_close.shift(48)).replace([np.inf, -np.inf], np.nan).fillna(0.0).clip(-0.5, 0.5)
    )
    ema_36 = _ema(close, 36)
    ema_84 = _ema(close, 84)
    ema_200 = out["ema_200"]
    ema_336 = _ema(close, 336)

    out["mtf_4x_ema_trend"] = ((ema_36 - ema_84) / ema_84.replace(0.0, np.nan)).fillna(0.0).clip(-0.5, 0.5)
    out["mtf_4x_rsi"] = (compute_rsi(close, 56) / 100.0).fillna(0.5)
    out["mtf_16x_ema_trend"] = ((ema_84 - ema_200) / ema_200.replace(0.0, np.nan)).fillna(0.0).clip(-0.5, 0.5)
    out["mtf_16x_dist"] = ((close - ema_336) / ema_336.replace(0.0, np.nan)).fillna(0.0).clip(-0.8, 0.8)

    vol_60 = out["ret_1"].rolling(60, min_periods=20).std(ddof=0)
    out["vol_regime_ratio"] = (
        (out["rolling_vol_20"] / (vol_60 + 1e-9)).replace([np.inf, -np.inf], np.nan).fillna(1.0).clip(0.2, 4.0)
    )
    abs_move_14 = (close - close.shift(14)).abs()
    path_len_14 = close.diff().abs().rolling(14, min_periods=14).sum()
    out["efficiency_ratio_14"] = (
        (abs_move_14 / (path_len_14 + 1e-9)).replace([np.inf, -np.inf], np.nan).fillna(0.5).clip(0.0, 1.0)
    )

    if "btc_close" in out.columns:
        btc_close = pd.to_numeric(out["btc_close"], errors="coerce").replace(0.0, np.nan)
        btc_r6 = np.log(btc_close / btc_close.shift(6)).replace([np.inf, -np.inf], np.nan).fillna(0.0).clip(-0.4, 0.4)
        btc_r12 = np.log(btc_close / btc_close.shift(12)).replace([np.inf, -np.inf], np.nan).fillna(0.0).clip(-0.5, 0.5)
        btc_r24 = np.log(btc_close / btc_close.shift(24)).replace([np.inf, -np.inf], np.nan).fillna(0.0).clip(-0.6, 0.6)
        asset_r12 = out["ret_12"].fillna(0.0)
        out["btc_ret_6"] = btc_r6
        out["btc_ret_24"] = btc_r24
        out["btc_rel_strength_12"] = (asset_r12 - btc_r12).clip(-0.5, 0.5)
    else:
        out["btc_ret_6"] = 0.0
        out["btc_ret_24"] = 0.0
        out["btc_rel_strength_12"] = 0.0

    return out


def summarize_latest_technicals(featured_df: pd.DataFrame) -> dict[str, float]:
    """Extract a clean numeric summary of the latest closed bar for logging and LLM prompts."""
    row = featured_df.iloc[-1]
    return {
        "close": round(float(row["close"]), 6),
        "ema_21": round(float(row["ema_21"]), 6),
        "ema_50": round(float(row["ema_50"]), 6),
        "ema_200": round(float(row["ema_200"]), 6),
        "rsi_14": round(float(row["rsi_14_raw"]), 2),
        "adx_14": round(float(row["adx_14_raw"]), 2),
        "atr_14": round(float(row["atr_14"]), 6),
        "atr_pct": round(float(row["atr_pct"]) * 100.0, 3),
        "macd_hist_bps": round(float(row["macd_hist_norm"]) * 10000.0, 2),
        "bb_pct_b": round(float(row["bb_pct_b"]), 3),
        "bb_width": round(float(row.get("bb_width", 0.04)) if pd.notna(row.get("bb_width")) else 0.04, 5),
        "ret_24h_pct": round(float(row["ret_24"]) * 100.0 if pd.notna(row["ret_24"]) else 0.0, 2),
        "vol_zscore_20": round(
            float(row["vol_zscore_20"]) if pd.notna(row["vol_zscore_20"]) else 0.0, 2
        ),
        "vol_regime_ratio": round(
            float(row.get("vol_regime_ratio", 1.0)) if pd.notna(row.get("vol_regime_ratio")) else 1.0, 3
        ),
        "funding_rate_bps": round(float(row.get("funding_rate_bps", 0.0)), 2),
        "oi_change_6_pct": round(float(row.get("oi_change_6", 0.0)) * 100.0, 2),
        "fear_greed": round(float(row.get("fng_norm", 0.5)) * 100.0, 1),
        "efficiency_ratio": round(float(row.get("efficiency_ratio_14", 0.5)), 3),
        "efficiency_ratio_14": round(float(row.get("efficiency_ratio_14", 0.5)), 3),
        "mtf_trend_bps": round(float(row.get("mtf_4x_ema_trend", 0.0)) * 10000.0, 2),
        "mtf_4x_ema_trend": round(
            float(row.get("mtf_4x_ema_trend", 0.0)) if pd.notna(row.get("mtf_4x_ema_trend")) else 0.0, 6
        ),
        "mtf_16x_ema_trend": round(
            float(row.get("mtf_16x_ema_trend", 0.0)) if pd.notna(row.get("mtf_16x_ema_trend")) else 0.0, 6
        ),
        "btc_rel_strength_12": round(
            float(row.get("btc_rel_strength_12", 0.0)) if pd.notna(row.get("btc_rel_strength_12")) else 0.0, 5
        ),
    }
