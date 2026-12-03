"""Tests for purged walk-forward splits and LightGBM signal manager."""

from __future__ import annotations

import numpy as np

from bot.data.market_data import generate_synthetic_ohlcv
from bot.ml.model import SignalModelManager, purged_walk_forward_splits


def test_purged_walk_forward_splits_enforce_embargo():
    embargo = 6
    splits = purged_walk_forward_splits(n_samples=500, n_splits=5, embargo_bars=embargo)
    assert len(splits) == 5

    prev_test_end = -1
    for train_idx, test_idx in splits:
        assert len(train_idx) >= 30
        assert len(test_idx) >= 15
        # Strict temporal embargo between last train index and first test index
        assert test_idx[0] - train_idx[-1] > embargo
        # Non-overlapping chronological test folds
        assert test_idx[0] >= prev_test_end
        prev_test_end = test_idx[-1] + 1


def test_walk_forward_train_save_load_and_predict(tmp_path):
    df = generate_synthetic_ohlcv(bars=450, start_price=60000.0, seed=123)
    mgr = SignalModelManager(models_dir=tmp_path, horizon_bars=4, target_return_pct=0.005)

    wf = mgr.train_walk_forward("BTC/USDT", "1h", df, n_splits=4, save=True)
    assert wf.model_path is not None and wf.model_path.exists()
    assert wf.metrics["oos_samples"] > 100
    assert 0.0 <= wf.metrics["oos_roc_auc"] <= 1.0
    assert len(wf.top_features) > 0

    valid_probs = wf.oos_probabilities.dropna()
    assert ((valid_probs >= 0.0) & (valid_probs <= 1.0)).all()

    # Reload in a fresh manager instance and run inference
    mgr2 = SignalModelManager(models_dir=tmp_path, horizon_bars=4, target_return_pct=0.005)
    snap = mgr2.predict_latest("BTC/USDT", "1h", df, auto_train=False)
    assert 0.0 <= snap.prob_up <= 1.0
    assert snap.signal in ("BUY", "SELL", "HOLD")
    assert snap.atr > 0
    assert len(mgr2.list_saved_models()) == 1
