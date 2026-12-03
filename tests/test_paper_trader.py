"""Tests for PaperTradingEngine lifecycle, fills, SL/TP exits, and SQLite persistence."""

from __future__ import annotations

import pytest

from bot.ai.gemini_validator import GeminiTradeValidator
from bot.config import BotConfig
from bot.data.market_data import MarketDataService
from bot.data.news_feed import NewsFeedService
from bot.database import Database
from bot.engine.paper_trader import PaperTradingEngine
from bot.ml.model import MLSignalSnapshot, SignalModelManager
from bot.risk.risk_manager import RiskManager, RiskParams


def _build_engine(tmp_path):
    cfg = BotConfig(
        data_dir=tmp_path / "data",
        watchlist="BTC/USDT",
        timeframe="1h",
        initial_capital=10000.0,
        history_bars=320,
    )
    cfg.ensure_dirs()
    db = Database(cfg.db_path, initial_capital=cfg.initial_capital)
    md = MarketDataService(db=db, exchange_id="binance", offline_mode=True)
    news = NewsFeedService(offline_mode=True)
    ml = SignalModelManager(models_dir=cfg.models_dir)
    gem = GeminiTradeValidator(api_key="")
    rm = RiskManager(RiskParams())
    return PaperTradingEngine(cfg, db, md, news, ml, gem, rm), db, md


@pytest.mark.asyncio
async def test_paper_engine_opens_and_closes_position_via_stop_loss(tmp_path, monkeypatch):
    engine, db, _md = _build_engine(tmp_path)

    # Force deterministic BUY signal on first cycle
    def fake_predict(symbol, timeframe, df, auto_train=True):
        return MLSignalSnapshot(
            symbol=symbol,
            timeframe=timeframe,
            prob_up=0.72,
            signal="BUY",
            confidence=0.44,
            price=65000.0,
            atr=1000.0,
            technicals={"close": 65000.0, "ema_21": 65200.0, "ema_50": 64000.0, "rsi_14": 55.0, "adx_14": 25.0, "atr_pct": 1.5},
            model_metrics={},
        )

    monkeypatch.setattr(engine.model_manager, "predict_latest", fake_predict)
    monkeypatch.setattr(engine.market_data, "fetch_ticker_price", lambda sym: 65000.0)

    res1 = await engine.run_cycle(symbols=["BTC/USDT"], log_neutral=True)
    assert any(ev["action"] == "BUY_OPENED" for ev in res1["events"])

    pos = db.get_position("BTC/USDT")
    assert pos is not None
    assert db.get_account_state()["cash"] < 10000.0
    assert len(db.get_ai_logs(limit=10)) >= 1

    # Simulate price crashing below stop_loss on next cycle
    crash_price = pos["stop_loss"] * 0.95
    monkeypatch.setattr(engine.market_data, "fetch_ticker_price", lambda sym: crash_price)

    def fake_hold(symbol, timeframe, df, auto_train=True):
        return MLSignalSnapshot(
            symbol=symbol,
            timeframe=timeframe,
            prob_up=0.50,
            signal="HOLD",
            confidence=0.0,
            price=crash_price,
            atr=1000.0,
            technicals={"close": crash_price, "ema_21": 64000.0, "ema_50": 64500.0, "rsi_14": 35.0, "adx_14": 28.0, "atr_pct": 1.6},
            model_metrics={},
        )

    monkeypatch.setattr(engine.model_manager, "predict_latest", fake_hold)
    res2 = await engine.run_cycle(symbols=["BTC/USDT"], log_neutral=False)
    assert any(ev["action"] == "STOP_LOSS" for ev in res2["events"])
    assert db.get_position("BTC/USDT") is None

    trades = db.get_trades(limit=10)
    assert len(trades) == 1
    assert trades[0]["reason"] == "STOP_LOSS"
    assert trades[0]["realized_pnl"] < 0
