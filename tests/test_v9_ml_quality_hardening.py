"""Regression tests for ML overfitting hardening, Model Quality Gate, and asymmetric SHORT win-prob."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from bot.ai.gemini_validator import GeminiTradeValidator
from bot.config import BotConfig
from bot.data.market_data import MarketDataService, generate_synthetic_ohlcv
from bot.data.news_feed import NewsFeedService
from bot.database import Database
from bot.engine.paper_trader import PaperTradingEngine
from bot.ml.drift_monitor import ModelDriftMonitor
from bot.ml.model import MLSignalSnapshot, SignalModelManager, evaluate_model_quality
from bot.quant.ev_kelly import compute_side_win_prob
from bot.risk.risk_manager import RiskManager, RiskParams


def test_model_quality_gate_blocks_low_auc_and_high_brier():
    bad_auc = evaluate_model_quality({"oos_roc_auc": 0.4086, "oos_brier_score": 0.24, "calibrated": False})
    assert bad_auc["passed"] is False
    assert "OOS AUC" in bad_auc["reason"]

    bad_brier = evaluate_model_quality({"oos_roc_auc": 0.55, "oos_brier_score": 0.29, "calibrated": True})
    assert bad_brier["passed"] is False
    assert "Brier" in bad_brier["reason"]

    good = evaluate_model_quality({"oos_roc_auc": 0.54, "oos_brier_score": 0.22, "calibrated": True})
    assert good["passed"] is True

    disabled = evaluate_model_quality({"oos_roc_auc": 0.35, "oos_brier_score": 0.35}, enabled=False)
    assert disabled["passed"] is True

    # Empty metrics (e.g. unit-test stubs) bypass gracefully
    bypass = evaluate_model_quality({})
    assert bypass["passed"] is True


def test_asymmetric_triple_barrier_short_win_prob_prevents_inflation():
    tb_metrics = {"labeling_mode": "triple_barrier", "positive_rate": 0.30}
    # When prob_up equals base positive_rate (0.30), SHORT edge should be neutral (0.50), NOT 0.70
    assert compute_side_win_prob(0.30, side="SHORT", model_metrics=tb_metrics) == pytest.approx(0.50, abs=1e-6)
    # Strong bearish signal (prob_up=0.15 < 0.30) yields positive SHORT edge (0.65)
    assert compute_side_win_prob(0.15, side="SHORT", model_metrics=tb_metrics) == pytest.approx(0.65, abs=1e-6)
    # LONG side is never altered
    assert compute_side_win_prob(0.62, side="LONG", model_metrics=tb_metrics) == pytest.approx(0.62, abs=1e-6)
    # Symmetric / forward_return keeps standard 1 - prob_up
    assert compute_side_win_prob(0.35, side="SHORT", model_metrics={"labeling_mode": "forward_return", "positive_rate": 0.30}) == pytest.approx(0.65, abs=1e-6)


@pytest.mark.asyncio
async def test_engine_blocks_entry_when_model_quality_fails(tmp_path, monkeypatch):
    cfg = BotConfig(
        data_dir=tmp_path / "data",
        watchlist="BTC/USDT",
        timeframe="1h",
        initial_capital=10000.0,
        history_bars=320,
        enable_model_quality_gate=True,
        min_model_oos_auc=0.51,
        max_model_brier_score=0.26,
    )
    cfg.ensure_dirs()
    db = Database(cfg.db_path, initial_capital=cfg.initial_capital)
    md = MarketDataService(db=db, exchange_id="binance", offline_mode=True)
    news = NewsFeedService(offline_mode=True)
    ml = SignalModelManager(models_dir=cfg.models_dir)
    gem = GeminiTradeValidator(api_key="")
    rm = RiskManager(RiskParams())
    engine = PaperTradingEngine(cfg, db, md, news, ml, gem, rm)

    def fake_bad_model_predict(symbol, timeframe, df, auto_train=True):
        return MLSignalSnapshot(
            symbol=symbol,
            timeframe=timeframe,
            prob_up=0.78,
            signal="BUY",
            confidence=0.56,
            price=65000.0,
            atr=1000.0,
            technicals={"close": 65000.0, "ema_21": 65200.0, "ema_50": 64000.0, "rsi_14": 55.0, "adx_14": 25.0, "atr_pct": 1.5},
            model_metrics={"oos_roc_auc": 0.4086, "oos_brier_score": 0.29, "calibrated": False},
        )

    monkeypatch.setattr(engine.model_manager, "predict_latest", fake_bad_model_predict)
    monkeypatch.setattr(engine.market_data, "fetch_ticker_price", lambda sym: 65000.0)

    res = await engine.run_cycle(symbols=["BTC/USDT"], log_neutral=True)
    assert any(ev["action"] == "MODEL_QUALITY_BLOCKED" for ev in res["events"])
    assert db.get_position("BTC/USDT") is None
    assert engine.funnel_tracker.rejections.get("MODEL_QUALITY_BLOCKED", 0) == 1
    assert engine.latest_scans["BTC/USDT"]["model_quality"]["passed"] is False


def test_ensemble_suppresses_calendar_noise_and_exposes_brier_skill(tmp_path):
    df = generate_synthetic_ohlcv(bars=600, start_price=60000.0, seed=55)
    mgr = SignalModelManager(models_dir=tmp_path, enable_alpha_features=True, enable_prob_calibration=True)
    wf = mgr.train_walk_forward("BTC/USDT", "1h", df, n_splits=4, save=True)

    assert wf.metrics["feature_count"] == 46
    assert wf.metrics["active_model_features"] == 31
    assert "oos_brier_baseline" in wf.metrics
    assert "oos_brier_skill" in wf.metrics
    assert "fold_auc_mean" in wf.metrics
    assert "fold_auc_std" in wf.metrics
    assert "model_quality_ok" in wf.metrics

    top_names = {item["feature"] for item in wf.top_features}
    assert top_names.isdisjoint({"sin_hour", "cos_hour", "sin_dow", "cos_dow"})


def test_drift_monitor_flags_low_quality_model(tmp_path):
    db = Database(tmp_path / "drift.db")
    monitor = ModelDriftMonitor(db=db, retrain_interval_days=7)
    metrics = {
        "trained_at": datetime.now(timezone.utc).isoformat(),
        "oos_roc_auc": 0.41,
        "oos_accuracy": 0.52,
    }
    res = monitor.assess_health("ETH/USDT", "1h", metrics)
    assert res.status == "LOW_QUALITY"
    assert res.should_retrain is False
    assert res.trigger_reason == "LOW_AUC_GUARD"


def test_config_supports_deep_history_and_quality_gate_fields():
    cfg = BotConfig(history_bars=5000, min_model_oos_auc=0.52, max_model_brier_score=0.25)
    pub = cfg.to_public_dict()
    assert pub["history_bars"] == 5000
    assert pub["enable_model_quality_gate"] is True
    assert pub["min_model_oos_auc"] == 0.52
    assert pub["max_model_brier_score"] == 0.25


def test_sync_exchange_capital_rebases_to_free_usdt_when_total_exceeds_free(tmp_path, monkeypatch):
    """Bybit UTA can report total > free (e.g. locked collateral); syncing when flat must not trip daily loss."""
    cfg = BotConfig(
        data_dir=tmp_path / "data",
        execution_mode="EXCHANGE_TESTNET",
        testnet_exchange="bybit",
        market_type="futures",
        max_daily_loss_pct=0.04,
        max_total_drawdown_pct=0.15,
    )
    cfg.ensure_dirs()
    db = Database(cfg.db_path, initial_capital=484.02)
    md = MarketDataService(db=db, exchange_id="binance", offline_mode=True)
    news = NewsFeedService(offline_mode=True)
    ml = SignalModelManager(models_dir=cfg.models_dir)
    gem = GeminiTradeValidator(api_key="")
    rm = RiskManager(RiskParams(max_daily_loss_pct=0.04, max_total_drawdown_pct=0.15, market_type="futures"))
    engine = PaperTradingEngine(cfg, db, md, news, ml, gem, rm)

    monkeypatch.setattr(
        engine,
        "get_exchange_balance_snapshot",
        lambda force=False: {
            "active": True,
            "mode": "EXCHANGE_TESTNET",
            "exchange": "bybit",
            "market_type": "futures",
            "connected": True,
            "usdt_free": 40.99,
            "usdt_total": 484.02,
            "balances": {"USDT": {"total": 484.02, "free": 40.99}},
        },
    )

    res = engine.sync_capital_from_exchange_sync()
    summary = res["summary"]
    assert summary["cash"] == pytest.approx(40.99, abs=0.01)
    assert summary["initial_capital"] == pytest.approx(40.99, abs=0.01)
    assert summary["peak_equity"] == pytest.approx(40.99, abs=0.01)
    assert summary["daily_pnl_pct"] == pytest.approx(0.0, abs=0.01)
    assert summary["drawdown_pct"] == pytest.approx(0.0, abs=0.01)
    assert summary["circuit_breaker_ok"] is True

