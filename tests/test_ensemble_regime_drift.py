"""Tests for LightGBM+XGBoost ensemble, regime switching, and model drift monitor."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import numpy as np

from bot.data.market_data import TIMEFRAME_MS, generate_synthetic_ohlcv
from bot.database import Database
from bot.ml.drift_monitor import ModelDriftMonitor
from bot.ml.model import SignalModelManager
from bot.ml.regime import blend_signal_with_regime, detect_regime_from_row


def test_ensemble_lgbm_xgboost_trains_and_exposes_component_metrics(tmp_path):
    df = generate_synthetic_ohlcv(bars=450, start_price=60000.0, seed=77)
    mgr = SignalModelManager(
        models_dir=tmp_path,
        enable_ensemble_xgb=True,
        lgbm_weight=0.55,
        enable_regime_switching=True,
    )
    wf = mgr.train_walk_forward("BTC/USDT", "1h", df, n_splits=4, save=True)

    assert wf.metrics["model_type"] == "LightGBM+XGBoost Ensemble"
    assert 0.0 <= wf.metrics["lgbm_oos_roc_auc"] <= 1.0
    assert 0.0 <= wf.metrics["xgb_oos_roc_auc"] <= 1.0
    assert 0.0 <= wf.metrics["oos_roc_auc"] <= 1.0

    snap = mgr.predict_latest("BTC/USDT", "1h", df, auto_train=False)
    assert 0.0 <= snap.lgbm_prob <= 1.0
    assert 0.0 <= snap.xgb_prob <= 1.0
    assert 0.0 <= snap.ensemble_prob <= 1.0
    assert snap.regime in ("TRENDING_UP", "TRENDING_DOWN", "SIDEWAYS", "HIGH_VOLATILITY")
    assert snap.regime_size_factor in (1.0, 0.85, 0.60, 0.50)


def test_regime_switcher_adapts_thresholds_and_sizing():
    up_row = {"atr_pct": 0.012, "bb_width": 0.05, "adx_14_raw": 30.0, "ema_21": 105.0, "ema_50": 100.0, "ema_9_21_diff": 0.01, "ema_21_50_diff": 0.02, "macd_hist_norm": 0.002, "di_diff": 0.25, "rsi_14_raw": 58.0, "bb_pct_b": 0.7, "stoch_k": 0.7}
    down_row = {"atr_pct": 0.014, "bb_width": 0.06, "adx_14_raw": 28.0, "ema_21": 95.0, "ema_50": 100.0, "ema_9_21_diff": -0.01, "ema_21_50_diff": -0.02, "macd_hist_norm": -0.002, "di_diff": -0.25, "rsi_14_raw": 32.0, "bb_pct_b": 0.15, "stoch_k": 0.2}
    side_row = {"atr_pct": 0.010, "bb_width": 0.03, "adx_14_raw": 14.0, "ema_21": 100.2, "ema_50": 100.0, "ema_9_21_diff": 0.0, "ema_21_50_diff": 0.0, "macd_hist_norm": 0.0, "di_diff": 0.0, "rsi_14_raw": 28.0, "bb_pct_b": 0.05, "stoch_k": 0.1}
    vol_row = {"atr_pct": 0.045, "bb_width": 0.18, "adx_14_raw": 35.0, "ema_21": 105.0, "ema_50": 100.0, "rsi_14_raw": 50.0, "bb_pct_b": 0.5, "stoch_k": 0.5}

    assert detect_regime_from_row(up_row)[0] == "TRENDING_UP"
    assert detect_regime_from_row(down_row)[0] == "TRENDING_DOWN"
    assert detect_regime_from_row(side_row)[0] == "SIDEWAYS"
    assert detect_regime_from_row(vol_row)[0] == "HIGH_VOLATILITY"

    d_up = blend_signal_with_regime(0.60, up_row, base_buy_threshold=0.56, enable_regime_switching=True)
    d_down = blend_signal_with_regime(0.60, down_row, base_buy_threshold=0.56, enable_regime_switching=True)
    d_vol = blend_signal_with_regime(0.60, vol_row, base_buy_threshold=0.56, enable_regime_switching=True)

    assert d_up.active_strategy == "TREND_FOLLOWING"
    assert d_up.regime_size_factor == 1.0
    assert d_down.active_strategy == "DEFENSIVE_COUNTERTREND"
    assert d_down.effective_buy_threshold > d_up.effective_buy_threshold
    assert d_down.regime_size_factor == 0.60
    assert d_vol.active_strategy == "VOLATILITY_SHIELD"
    assert d_vol.regime_size_factor == 0.50


def test_drift_monitor_evaluates_outcomes_and_flags_drift_and_schedule(tmp_path):
    db = Database(tmp_path / "drift.db")
    monitor = ModelDriftMonitor(
        db=db,
        retrain_interval_days=7,
        drift_accuracy_drop_pct=0.08,
        min_evaluated_predictions=10,
    )
    df = generate_synthetic_ohlcv(bars=100, start_price=50000.0, timeframe="1h", seed=3)
    # Make prices steadily drop so optimistic predictions (prob=0.80) are all WRONG
    df["close"] = np.linspace(50000.0, 42000.0, len(df))

    for i in range(15):
        monitor.record_prediction(
            symbol="BTC/USDT",
            timeframe="1h",
            bar_timestamp=int(df.loc[i, "timestamp"]),
            entry_price=float(df.loc[i, "close"]),
            prob_up=0.80,
            horizon_bars=4,
            target_return_pct=0.005,
        )

    resolved = monitor.evaluate_pending_predictions("BTC/USDT", "1h", df)
    assert resolved == 15

    fresh_metrics = {
        "trained_at": datetime.now(timezone.utc).isoformat(),
        "oos_roc_auc": 0.61,
        "oos_accuracy": 0.62,
    }
    drift_res = monitor.assess_health("BTC/USDT", "1h", fresh_metrics)
    assert drift_res.status == "DRIFT_DETECTED"
    assert drift_res.should_retrain is True
    assert drift_res.trigger_reason == "DRIFT"
    assert drift_res.live_accuracy == 0.0

    # Also test scheduled retrain due when model is older than 7 days (fresh DB with no drift)
    db2 = Database(tmp_path / "sched.db")
    monitor2 = ModelDriftMonitor(db=db2, retrain_interval_days=7)
    old_metrics = {
        "trained_at": (datetime.now(timezone.utc) - timedelta(days=9)).isoformat(),
        "oos_roc_auc": 0.60,
        "oos_accuracy": 0.58,
    }
    sched_res = monitor2.assess_health("ETH/USDT", "1h", old_metrics)
    assert sched_res.status == "RETRAIN_DUE"
    assert sched_res.should_retrain is True
    assert sched_res.trigger_reason == "SCHEDULED"
