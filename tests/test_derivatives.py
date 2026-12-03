"""Tests for strictly causal derivatives/Fear & Greed merge and feature extraction."""

from __future__ import annotations

import numpy as np
import pandas as pd

from bot.data.derivatives import DerivativesDataService, merge_derivatives_causal
from bot.data.market_data import generate_synthetic_ohlcv
from bot.database import Database
from bot.features.indicators import DERIVATIVES_FEATURE_COLUMNS, FEATURE_COLUMNS, WARMUP_BARS, build_feature_frame


def test_derivatives_merge_is_strictly_causal():
    """Future Funding Rate, Open Interest, and Fear & Greed spikes must never leak backward."""
    ohlcv = generate_synthetic_ohlcv(bars=120, seed=5)
    ts = ohlcv["timestamp"].to_numpy()

    funding = pd.DataFrame(
        {
            "timestamp": [ts[10], ts[60], ts[90]],
            "value": [0.0001, 0.0002, 0.0050],
        }
    )
    oi = pd.DataFrame(
        {
            "timestamp": [ts[20], ts[70]],
            "value": [1e9, 5e9],
        }
    )
    fng = pd.DataFrame(
        {
            "timestamp": [ts[30], ts[80]],
            "value": [40.0, 95.0],
        }
    )

    merged = merge_derivatives_causal(ohlcv, funding, oi, fng)

    # Leading bars before first observation must get neutral defaults (NEVER backfilled!)
    assert merged.loc[5, "funding_rate"] == 0.0
    assert merged.loc[15, "fear_greed"] == 50.0
    assert pd.isna(merged.loc[10, "open_interest"])

    # Bar 59 must see ts[10] funding (0.0001), NOT ts[60] (0.0002)
    assert merged.loc[59, "funding_rate"] == 0.0001
    assert merged.loc[60, "funding_rate"] == 0.0002
    assert merged.loc[89, "funding_rate"] == 0.0002
    assert merged.loc[90, "funding_rate"] == 0.0050

    # Bar 79 must see F&G 40, NOT 95
    assert merged.loc[79, "fear_greed"] == 40.0
    assert merged.loc[80, "fear_greed"] == 95.0


def test_offline_derivatives_enrichment_produces_all_36_features(tmp_path):
    db = Database(tmp_path / "deriv.db")
    svc = DerivativesDataService(db=db, offline_mode=True)
    df = generate_synthetic_ohlcv(bars=240, seed=19)
    enriched = svc.enrich_ohlcv(df, "BTC/USDT", timeframe="1h", enabled=True)
    featured = build_feature_frame(enriched)

    assert len(FEATURE_COLUMNS) == 36
    for col in DERIVATIVES_FEATURE_COLUMNS:
        assert col in featured.columns
    post = featured.iloc[WARMUP_BARS:]
    assert not post[FEATURE_COLUMNS].isna().any().any()
    assert np.isfinite(post[FEATURE_COLUMNS].to_numpy()).all()
