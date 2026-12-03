"""Tests for AI Veto Scorecard, Regime PnL analytics, CSV/Markdown exports, and live Partial TP1."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from bot.ai.gemini_validator import GeminiTradeValidator
from bot.analytics.evaluator import (
    compute_ai_veto_scorecard,
    compute_trade_analytics,
    export_ai_logs_csv,
    export_equity_csv,
    export_trades_csv,
    export_weekly_journal_markdown,
)
from bot.config import BotConfig
from bot.data.market_data import TIMEFRAME_MS, MarketDataService, generate_synthetic_ohlcv
from bot.data.news_feed import NewsFeedService
from bot.database import Database
from bot.engine.paper_trader import PaperTradingEngine
from bot.ml.model import MLSignalSnapshot, SignalModelManager
from bot.risk.risk_manager import RiskManager, RiskParams


def test_ai_veto_scorecard_measures_saved_vs_missed(tmp_path):
    db = Database(tmp_path / "veto.db")
    md = MarketDataService(db=db, exchange_id="binance", offline_mode=True)

    df = generate_synthetic_ohlcv(bars=40, start_price=100.0, timeframe="1h", seed=1)
    # Bar 10 -> Bar 14 drops from 100 -> 90 (VETO saved -10%)
    df.loc[10, "close"] = 100.0
    df.loc[14, "close"] = 90.0
    # Bar 20 -> Bar 24 rallies from 100 -> 112 (APPROVE gained +12%)
    df.loc[20, "close"] = 100.0
    df.loc[24, "close"] = 112.0

    rows = [
        (int(r.timestamp), r.open, r.high, r.low, r.close, r.volume)
        for r in df.itertuples(index=False)
    ]
    db.upsert_ohlcv("binance", "BTC/USDT", "1h", rows)

    ts10 = datetime.fromtimestamp(int(df.loc[10, "timestamp"]) / 1000.0, tz=timezone.utc).isoformat()
    ts20 = datetime.fromtimestamp(int(df.loc[20, "timestamp"]) / 1000.0, tz=timezone.utc).isoformat()

    db.insert_ai_log(
        symbol="BTC/USDT",
        timeframe="1h",
        ml_prob_up=0.64,
        ml_signal="BUY",
        decision="VETO",
        sentiment_score=-0.75,
        confidence=0.88,
        size_multiplier=0.0,
        market_regime="HIGH_VOLATILITY_NEWS",
        key_catalysts=["Exchange hack news"],
        reasoning="Berita buruk memicu VETO.",
        model_used="gemini-4-hydrogen",
        source="GEMINI_LIVE",
        price=100.0,
        executed_action="AI_VETOED",
        timestamp=ts10,
    )
    db.insert_ai_log(
        symbol="BTC/USDT",
        timeframe="1h",
        ml_prob_up=0.67,
        ml_signal="BUY",
        decision="APPROVE",
        sentiment_score=0.65,
        confidence=0.82,
        size_multiplier=1.0,
        market_regime="TRENDING_UP",
        key_catalysts=["ETF inflow"],
        reasoning="Tren naik sehat.",
        model_used="gemini-4-hydrogen",
        source="GEMINI_LIVE",
        price=100.0,
        executed_action="BUY_OPENED",
        timestamp=ts20,
    )

    sc = compute_ai_veto_scorecard(db=db, market_data=md, timeframe="1h", horizon_bars=4)
    assert sc["total_vetoes"] == 1
    assert sc["evaluated_vetoes"] == 1
    assert sc["veto_accuracy_pct"] == 100.0
    assert sc["avg_return_after_veto_pct"] == -10.0
    assert sc["estimated_avoided_loss_pct"] == 10.0
    assert sc["evaluated_approved"] == 1
    assert sc["approved_win_rate_pct"] == 100.0
    assert sc["avg_return_after_approve_pct"] == 12.0
    assert sc["ai_value_add_pct"] == 22.0


def test_trade_analytics_and_exports(tmp_path):
    db = Database(tmp_path / "ana.db", initial_capital=10000.0)
    md = MarketDataService(db=db, exchange_id="binance", offline_mode=True)

    log_id = db.insert_ai_log(
        symbol="ETH/USDT",
        timeframe="1h",
        ml_prob_up=0.66,
        ml_signal="BUY",
        decision="APPROVE",
        sentiment_score=0.5,
        confidence=0.8,
        size_multiplier=1.0,
        market_regime="TRENDING_UP",
        key_catalysts=["Catalyst A"],
        reasoning="Bullish setup.",
        model_used="gemini-4-hydrogen",
        source="GEMINI_LIVE",
        price=3000.0,
        executed_action="BUY_OPENED",
    )
    db.insert_trade(
        symbol="ETH/USDT",
        side="LONG",
        qty=0.5,
        entry_price=3000.0,
        exit_price=3150.0,
        fee=3.0,
        slippage_cost=1.0,
        realized_pnl=72.0,
        realized_pnl_pct=4.8,
        reason="PARTIAL_TP1",
        opened_at="2026-12-01T10:00:00+00:00",
        closed_at="2026-12-01T12:00:00+00:00",
        ai_log_id=log_id,
    )
    db.insert_trade(
        symbol="ETH/USDT",
        side="LONG",
        qty=0.5,
        entry_price=3000.0,
        exit_price=3240.0,
        fee=3.0,
        slippage_cost=1.0,
        realized_pnl=117.0,
        realized_pnl_pct=7.8,
        reason="TAKE_PROFIT",
        opened_at="2026-12-01T10:00:00+00:00",
        closed_at="2026-12-01T15:00:00+00:00",
        ai_log_id=log_id,
    )

    ta = compute_trade_analytics(db)
    assert ta["total_trades"] == 2
    assert ta["by_regime"][0]["label"] == "TRENDING_UP"
    assert ta["by_regime"][0]["total_pnl"] == 189.0
    assert {r["label"] for r in ta["by_reason"]} == {"PARTIAL_TP1", "TAKE_PROFIT"}
    assert ta["live_monte_carlo"]["available"] is True

    trades_csv = export_trades_csv(db.get_trades(limit=50))
    logs_csv = export_ai_logs_csv(db.get_ai_logs(limit=50))
    eq_csv = export_equity_csv(db.get_equity_snapshots(limit=50))
    assert "realized_pnl" in trades_csv and "PARTIAL_TP1" in trades_csv
    assert "market_regime" in logs_csv and "Catalyst A" in logs_csv
    assert "equity" in eq_csv

    veto_sc = compute_ai_veto_scorecard(db, md)
    md_report = export_weekly_journal_markdown(
        summary={"mode": "PAPER_TRADING", "initial_capital": 10000.0, "equity": 10189.0, "cash": 10189.0, "total_pnl": 189.0, "total_pnl_pct": 1.89, "drawdown_pct": 0.0, "total_trades": 2, "win_rate_pct": 100.0, "profit_factor": 189.0},
        trade_analytics=ta,
        veto_scorecard=veto_sc,
        drift_overview={"symbols": []},
        trades=db.get_trades(limit=50),
        ai_logs=db.get_ai_logs(limit=50),
    )
    assert "# Jurnal Evaluasi Trading" in md_report
    assert "TRENDING_UP" in md_report


@pytest.mark.asyncio
async def test_paper_engine_triggers_partial_tp1_and_breakeven(tmp_path, monkeypatch):
    cfg = BotConfig(
        data_dir=tmp_path / "data",
        watchlist="BTC/USDT",
        timeframe="1h",
        initial_capital=10000.0,
        history_bars=320,
        enable_partial_tp=True,
        partial_tp_ratio=0.50,
        atr_sl_mult=2.0,
        atr_tp1_mult=1.5,
        atr_tp_mult=4.0,
        move_sl_to_breakeven_on_tp1=True,
    )
    cfg.ensure_dirs()
    db = Database(cfg.db_path, initial_capital=cfg.initial_capital)
    md = MarketDataService(db=db, exchange_id="binance", offline_mode=True)
    news = NewsFeedService(offline_mode=True)
    ml = SignalModelManager(models_dir=cfg.models_dir)
    gem = GeminiTradeValidator(api_key="")
    rm = RiskManager(
        RiskParams(
            enable_partial_tp=True,
            partial_tp_ratio=0.50,
            atr_sl_mult=2.0,
            atr_tp1_mult=1.5,
            atr_tp_mult=4.0,
            move_sl_to_breakeven_on_tp1=True,
        )
    )
    engine = PaperTradingEngine(cfg, db, md, news, ml, gem, rm)

    df_base = md.fetch_ohlcv("BTC/USDT", timeframe="1h", limit=320)
    base_price = float(df_base["close"].iloc[-1])

    monkeypatch.setattr(
        engine.model_manager,
        "predict_latest",
        lambda sym, tf, df, auto_train=True: MLSignalSnapshot(
            symbol=sym,
            timeframe=tf,
            prob_up=0.75,
            signal="BUY",
            confidence=0.50,
            price=base_price,
            atr=base_price * 0.015,
            technicals={"close": base_price, "ema_21": base_price * 1.002, "ema_50": base_price * 0.99, "rsi_14": 55.0, "adx_14": 25.0, "atr_pct": 1.5},
            model_metrics={},
            bar_timestamp=int(df["timestamp"].iloc[-1]),
        ),
    )
    monkeypatch.setattr(engine.market_data, "fetch_ticker_price", lambda sym: base_price)

    res1 = await engine.run_cycle(symbols=["BTC/USDT"], log_neutral=True)
    assert any(ev["action"] == "BUY_OPENED" for ev in res1["events"])
    pos1 = db.get_position("BTC/USDT")
    assert pos1 is not None and pos1["tp1_hit"] is False
    orig_qty = pos1["qty"]
    tp1_target = pos1["tp1_price"]

    # Price rises strictly between TP1 and TP2 on the latest candle
    tp1_hit_price = (tp1_target + pos1["take_profit"]) * 0.50
    assert tp1_target < tp1_hit_price < pos1["take_profit"]
    df_next = df_base.copy()
    df_next.loc[df_next.index[-1], "high"] = tp1_hit_price
    df_next.loc[df_next.index[-1], "low"] = tp1_hit_price * 0.998
    df_next.loc[df_next.index[-1], "close"] = tp1_hit_price
    monkeypatch.setattr(engine.market_data, "fetch_ohlcv", lambda *a, **kw: df_next)
    monkeypatch.setattr(engine.market_data, "fetch_ticker_price", lambda sym: tp1_hit_price)
    monkeypatch.setattr(
        engine.model_manager,
        "predict_latest",
        lambda sym, tf, df, auto_train=True: MLSignalSnapshot(
            symbol=sym,
            timeframe=tf,
            prob_up=0.50,
            signal="HOLD",
            confidence=0.0,
            price=tp1_hit_price,
            atr=base_price * 0.015,
            technicals={"close": tp1_hit_price, "ema_21": tp1_hit_price, "ema_50": base_price * 0.995, "rsi_14": 62.0, "adx_14": 26.0, "atr_pct": 1.5},
            model_metrics={},
            bar_timestamp=int(df["timestamp"].iloc[-1]),
        ),
    )

    res2 = await engine.run_cycle(symbols=["BTC/USDT"], log_neutral=False)
    assert any(ev["action"] == "PARTIAL_TP1" for ev in res2["events"])

    pos2 = db.get_position("BTC/USDT")
    assert pos2 is not None
    assert pos2["tp1_hit"] is True
    assert abs(pos2["qty"] - orig_qty * 0.5) < 1e-6
    assert pos2["stop_loss"] > pos2["entry_price"]

    trades = db.get_trades(limit=10)
    assert len(trades) == 1
    assert trades[0]["reason"] == "PARTIAL_TP1"
    assert trades[0]["realized_pnl"] > 0
