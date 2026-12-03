"""Tests for causal technical indicators and anti-lookahead guarantee."""

from __future__ import annotations

import numpy as np

from bot.data.market_data import generate_synthetic_ohlcv
from bot.features.indicators import FEATURE_COLUMNS, WARMUP_BARS, build_feature_frame, summarize_latest_technicals


def test_feature_columns_populated_after_warmup():
    df = generate_synthetic_ohlcv(bars=300, seed=7)
    featured = build_feature_frame(df)

    for col in FEATURE_COLUMNS:
        assert col in featured.columns, f"Missing feature column: {col}"

    post_warmup = featured.iloc[WARMUP_BARS:]
    assert not post_warmup[FEATURE_COLUMNS].isna().any().any()
    assert (post_warmup["rsi_14_raw"] >= 0.0).all()
    assert (post_warmup["rsi_14_raw"] <= 100.0).all()
    assert (post_warmup["atr_14"] >= 0.0).all()

    summary = summarize_latest_technicals(featured)
    assert summary["close"] > 0
    assert 0.0 <= summary["rsi_14"] <= 100.0


def test_strict_no_lookahead_leakage():
    """Mutating bars after index k must not change any feature at index <= k."""
    df_orig = generate_synthetic_ohlcv(bars=250, seed=11)
    df_mut = df_orig.copy()
    cutoff = 160

    # Wildly perturb all future bars strictly after cutoff
    df_mut.loc[cutoff + 1 :, ["open", "high", "low", "close"]] *= 3.5
    df_mut.loc[cutoff + 1 :, "volume"] *= 20.0

    feat_orig = build_feature_frame(df_orig)
    feat_mut = build_feature_frame(df_mut)

    for col in FEATURE_COLUMNS:
        a = feat_orig.loc[WARMUP_BARS:cutoff, col].to_numpy()
        b = feat_mut.loc[WARMUP_BARS:cutoff, col].to_numpy()
        assert np.allclose(a, b, rtol=1e-12, atol=1e-12), f"Look-ahead leakage detected in {col}"
