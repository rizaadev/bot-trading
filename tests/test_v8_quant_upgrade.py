"""Comprehensive tests for Octaviq v7.3 Quant Upgrade (Bayes, EV/Kelly, Vetting, Crew, Telemetry, API)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from bot.analytics.evaluator import compute_trade_analytics
from bot.api.server import create_app
from bot.config import BotConfig
from bot.data.market_data import MarketDataService, generate_synthetic_ohlcv
from bot.database import Database
from bot.quant import (
    DecisionFunnelTracker,
    PipelineStatusTracker,
    VettingThresholds,
    bayesian_fuse_probability,
    build_crew_overview,
    compute_equity_milestones,
    compute_watchlist_correlation_matrix,
    evaluate_ev_and_kelly,
    evaluate_pre_trade_vetting,
    select_crew_strategy,
)
from bot.risk.risk_manager import RiskManager, RiskParams


def test_bayesian_signal_fusion_updates_and_bounds():
    # Bullish OBI + crowded short funding + extreme fear should lift posterior above prior
    res_bull = bayesian_fuse_probability(
        prior_prob=0.55,
        orderbook={"obi": 0.65},
        derivatives={"funding_rate": -0.0012, "oi_change_24h": 0.06, "fear_greed_index": 15.0},
        sentiment_score=0.6,
        enabled=True,
    )
    assert res_bull.posterior_prob > res_bull.prior_prob
    assert res_bull.total_log_odds_delta <= 0.85
    assert len(res_bull.evidences) >= 4

    # Crowded long funding + negative OBI + extreme greed should lower posterior
    res_bear = bayesian_fuse_probability(
        prior_prob=0.62,
        orderbook={"obi": -0.70},
        derivatives={"funding_rate": 0.0015, "oi_change_24h": 0.25, "fear_greed_index": 88.0},
        enabled=True,
    )
    assert res_bear.posterior_prob < res_bear.prior_prob
    assert res_bear.total_log_odds_delta >= -0.85

    # Disabled fusion is an exact passthrough
    res_off = bayesian_fuse_probability(prior_prob=0.61, orderbook={"obi": 0.9}, enabled=False)
    assert res_off.posterior_prob == pytest.approx(0.61, abs=1e-4)
    assert res_off.total_log_odds_delta == 0.0


def test_ev_net_gate_and_fractional_kelly_sizing():
    # High prob + good R:R -> positive EV approved, Kelly multiplier active
    good = evaluate_ev_and_kelly(
        win_prob=0.62,
        entry_price=100.0,
        stop_loss=98.0,   # 2% risk
        take_profit=104.0,  # 4% reward (2:1 R:R)
        side="LONG",
        fee_rate=0.001,
        slippage_rate=0.0005,
        min_ev_edge_pct=0.0005,
        enable_ev_gate=True,
        enable_kelly_sizing=True,
        kelly_fraction=0.25,
        base_risk_per_trade_pct=0.015,
    )
    assert good.approved is True
    assert good.expected_value_pct > 0.01
    assert good.kelly_raw_fraction > 0.0
    assert 0.25 <= good.kelly_size_multiplier <= 1.5

    # Marginal prob + poor R:R after fees -> EV negative, rejected by EV gate
    bad = evaluate_ev_and_kelly(
        win_prob=0.45,
        entry_price=100.0,
        stop_loss=98.0,
        take_profit=101.8,
        side="LONG",
        fee_rate=0.001,
        slippage_rate=0.0005,
        min_ev_edge_pct=0.0005,
        enable_ev_gate=True,
        enable_kelly_sizing=True,
    )
    assert bad.approved is False
    assert bad.expected_value_pct < 0.0
    assert "EV Gate" in bad.reason

    # RiskManager integration enforces EV Gate and Fractional Kelly
    rm_ev = RiskManager(
        RiskParams(
            enable_ev_gate=True,
            min_ev_edge_pct=0.0005,
            enable_kelly_sizing=True,
            kelly_fraction=0.25,
        )
    )
    plan_reject = rm_ev.plan_long_entry(
        symbol="BTC/USDT",
        market_price=50000.0,
        atr=500.0,
        cash=10000.0,
        equity=10000.0,
        peak_equity=10000.0,
        day_start_equity=10000.0,
        open_positions_count=0,
        win_prob=0.35,
    )
    assert plan_reject.approved is False
    assert "EV Gate" in plan_reject.reason

    plan_ok = rm_ev.plan_long_entry(
        symbol="BTC/USDT",
        market_price=50000.0,
        atr=500.0,
        cash=10000.0,
        equity=10000.0,
        peak_equity=10000.0,
        day_start_equity=10000.0,
        open_positions_count=0,
        win_prob=0.65,
    )
    assert plan_ok.approved is True
    assert plan_ok.ev_net_pct > 0.0
    assert plan_ok.kelly_multiplier > 0.0


def test_pre_trade_microstructure_vetting_and_whipsaw():
    now = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)
    thr = VettingThresholds(
        enabled=True,
        max_spread_pct=0.0035,
        min_orderbook_depth_usd=25_000.0,
        min_obi_for_long=-0.60,
        max_abs_funding_rate=0.0015,
        whipsaw_sl_limit=2,
        whipsaw_cooldown_minutes=90,
    )

    ok_res = evaluate_pre_trade_vetting(
        symbol="ETH/USDT",
        side="LONG",
        orderbook={"spread_pct": 0.0004, "bid_depth_usd": 120_000.0, "ask_depth_usd": 110_000.0, "obi": 0.04},
        derivatives={"funding_rate": 0.0002, "oi_change_24h": 0.05},
        recent_symbol_trades=[],
        thresholds=thr,
        now_utc=now,
    )
    assert ok_res.passed is True

    # Trigger spread + thin depth + crowded funding + whipsaw cooldown
    recent_sl = [
        {"reason": "STOP_LOSS", "realized_pnl": -55.0, "closed_at": (now - timedelta(minutes=15)).isoformat()},
        {"reason": "STOP_LOSS_WS", "realized_pnl": -48.0, "closed_at": (now - timedelta(minutes=50)).isoformat()},
    ]
    bad_res = evaluate_pre_trade_vetting(
        symbol="SOL/USDT",
        side="LONG",
        orderbook={"spread_pct": 0.009, "bid_depth_usd": 8_000.0, "ask_depth_usd": 9_000.0, "obi": -0.75},
        derivatives={"funding_rate": 0.0025, "oi_change_24h": 0.45},
        recent_symbol_trades=recent_sl,
        thresholds=thr,
        now_utc=now,
    )
    assert bad_res.passed is False
    assert len(bad_res.failed_reasons) >= 5


def test_strategy_crew_selection_auto_throttle_and_db_attribution(tmp_path):
    # Contrarian fires on extreme negative funding BUY
    c1 = select_crew_strategy(
        regime="SIDEWAYS",
        signal="BUY",
        derivatives={"funding_rate": -0.0009, "fear_greed_index": 18.0},
        all_trades=[],
        enabled=True,
    )
    assert c1.strategy_id == "DERIVATIVES_CONTRARIAN"
    assert c1.status == "ACTIVE"

    # 3 consecutive losses -> THROTTLED (0.5x health mult)
    losing_trades = [
        {"strategy_id": "DIP_HUNTER", "realized_pnl": -30.0},
        {"strategy_id": "DIP_HUNTER", "realized_pnl": -25.0},
        {"strategy_id": "DIP_HUNTER", "realized_pnl": -20.0},
    ]
    c_throt = select_crew_strategy(
        regime="SIDEWAYS",
        signal="BUY",
        derivatives={"funding_rate": 0.0001, "fear_greed_index": 50.0},
        all_trades=losing_trades,
        enabled=True,
    )
    assert c_throt.strategy_id == "DIP_HUNTER"
    assert c_throt.status == "THROTTLED"
    assert c_throt.allowed is True
    assert c_throt.size_multiplier < 0.9

    # 4 consecutive losses -> PAUSED
    c_paused = select_crew_strategy(
        regime="SIDEWAYS",
        signal="BUY",
        derivatives={"funding_rate": 0.0001, "fear_greed_index": 50.0},
        all_trades=losing_trades + [{"strategy_id": "DIP_HUNTER", "realized_pnl": -15.0}],
        enabled=True,
    )
    assert c_paused.status == "PAUSED"
    assert c_paused.allowed is False

    # DB persistence & analytics attribution by_strategy
    db = Database(tmp_path / "crew.db", initial_capital=10000.0)
    db.insert_trade(
        symbol="BTC/USDT",
        side="LONG",
        qty=0.1,
        entry_price=60000.0,
        exit_price=61800.0,
        fee=12.0,
        slippage_cost=3.0,
        realized_pnl=165.0,
        realized_pnl_pct=2.75,
        reason="TAKE_PROFIT",
        opened_at="2026-12-01T00:00:00+00:00",
        strategy_id="TREND_RIDER",
    )
    db.insert_trade(
        symbol="ETH/USDT",
        side="LONG",
        qty=1.0,
        entry_price=3000.0,
        exit_price=3090.0,
        fee=6.0,
        slippage_cost=1.5,
        realized_pnl=82.5,
        realized_pnl_pct=2.75,
        reason="TAKE_PROFIT",
        opened_at="2026-12-02T00:00:00+00:00",
        strategy_id="DIP_HUNTER",
    )
    ta = compute_trade_analytics(db)
    strat_labels = {row["label"] for row in ta["by_strategy"]}
    assert {"TREND_RIDER", "DIP_HUNTER"}.issubset(strat_labels)
    overview = build_crew_overview(db.get_trades(limit=50), [], {}, enabled=True)
    assert len(overview) == 9


def test_telemetry_funnel_correlation_and_milestones():
    funnel = DecisionFunnelTracker()
    funnel.begin_cycle()
    funnel.record_stage("scanned", 3)
    funnel.record_stage("data_fresh", 3)
    funnel.record_stage("ml_signal", 2)
    funnel.record_stage("vetting_pass", 1)
    funnel.record_rejection("VETTING_BLOCKED")
    f_dict = funnel.to_dict()
    assert f_dict["cycles_count"] == 1
    assert f_dict["rejections"]["VETTING_BLOCKED"] == 1

    pipe = PipelineStatusTracker()
    pipe.update("VETTING", "OK", "BTC/USDT", "spread 0.02%")
    items = {p["id"]: p for p in pipe.to_list()}
    assert items["VETTING"]["status"] == "OK"

    df_btc = generate_synthetic_ohlcv(bars=150, start_price=65000.0, seed=11)
    df_eth = df_btc.copy()
    df_eth["close"] = df_btc["close"] * 0.05  # perfectly correlated copy
    corr = compute_watchlist_correlation_matrix({"BTC/USDT": df_btc, "ETH/USDT": df_eth}, warn_threshold=0.85)
    assert corr["available"] is True
    assert len(corr["high_corr_pairs"]) == 1
    assert corr["matrix"][0][1] == pytest.approx(1.0, abs=1e-3)

    ms = compute_equity_milestones(initial_capital=10000.0, equity=11200.0, peak_equity=11500.0, max_total_drawdown_pct=0.15)
    assert ms["current_multiple"] == pytest.approx(1.12, abs=1e-3)
    assert ms["next_target_multiple"] == 1.25
    assert ms["drawdown_pct"] > 0.0


def test_api_v73_orderbook_telemetry_settings_and_ui(tmp_path):
    cfg = BotConfig(data_dir=tmp_path / "data", auth_enabled=False)
    app = create_app(config=cfg, offline_mode=True, auth_enabled=False)
    with TestClient(app) as client:
        # HTML renders new containers
        home = client.get("/")
        assert home.status_code == 200
        assert "Octaviq Quant Terminal" in home.text
        assert "miniOrderBookPane" in home.text
        assert "decisionFunnelPane" in home.text
        assert "crewPipelinePane" in home.text
        assert "liveCorrWrap" in home.text
        assert "equityMilestonesBox" in home.text

        # Order book endpoint
        ob_res = client.get("/api/market/orderbook?symbol=BTC/USDT&depth=8")
        assert ob_res.status_code == 200
        ob = ob_res.json()
        assert ob["symbol"] == "BTC/USDT"
        assert len(ob["bids"]) == 8
        assert len(ob["asks"]) == 8
        assert ob["spread_pct"] >= 0.0

        # /api/market includes orderbook
        mkt = client.get("/api/market?symbol=BTC/USDT&limit=120")
        assert mkt.status_code == 200
        assert "orderbook" in mkt.json()

        # /api/quant/telemetry returns all 5 structures
        qt_res = client.get("/api/quant/telemetry?refresh_correlation=true")
        assert qt_res.status_code == 200
        qt = qt_res.json()
        assert "funnel" in qt
        assert "pipeline_status" in qt
        assert "strategy_crew" in qt and len(qt["strategy_crew"]) == 9
        assert "correlation_matrix" in qt and qt["correlation_matrix"]["available"] is True
        assert "equity_milestones" in qt

        # /api/settings accepts and persists v7.3 quant fields
        put = client.put(
            "/api/settings",
            json={
                "enable_bayesian_fusion": True,
                "enable_ev_gate": True,
                "min_ev_edge_pct": 0.001,
                "enable_kelly_sizing": True,
                "kelly_fraction": 0.30,
                "enable_microstructure_vetting": True,
                "vetting_min_depth_usd": 30000.0,
                "vetting_max_abs_funding": 0.0012,
                "whipsaw_sl_limit": 3,
                "whipsaw_cooldown_minutes": 60,
                "enable_strategy_crew": True,
            },
        )
        assert put.status_code == 200
        saved = put.json()
        assert saved["enable_kelly_sizing"] is True
        assert saved["kelly_fraction"] == pytest.approx(0.30)
        assert saved["whipsaw_sl_limit"] == 3
        assert saved["vetting_min_depth_usd"] == pytest.approx(30000.0)


def test_ws_stream_sticky_provider_and_cooldown():
    import time
    from bot.data.ws_stream import ExchangeWebSocketStream

    ws = ExchangeWebSocketStream(exchange_id="binance", symbols=["BTC/USDT"])
    assert ws._ordered_providers() == ["binance", "bybit", "okx"]

    # Simulate binance geo-block cooldown + bybit succeeding
    ws._provider_cooldown_until["binance"] = time.time() + 600.0
    ws._last_good_provider = "bybit"
    ordered = ws._ordered_providers()
    assert ordered[0] == "bybit"
    assert ordered[-1] == "binance"


def test_crew_dynamic_sl_tp_and_backtester_v73_integration(tmp_path):
    from bot.engine.backtester import run_walk_forward_backtest
    from bot.ml.model import SignalModelManager
    from bot.quant import get_crew_sl_tp_factors

    trend_f = get_crew_sl_tp_factors("TREND_RIDER")
    dip_f = get_crew_sl_tp_factors("DIP_HUNTER")
    assert trend_f["tp_mult_factor"] > dip_f["tp_mult_factor"]
    assert trend_f["trailing_mult_factor"] > dip_f["trailing_mult_factor"]

    rm = RiskManager(RiskParams(atr_sl_mult=2.0, atr_tp_mult=3.0))
    plan_trend = rm.plan_long_entry(
        symbol="BTC/USDT",
        market_price=50000.0,
        atr=500.0,
        cash=10000.0,
        equity=10000.0,
        peak_equity=10000.0,
        day_start_equity=10000.0,
        open_positions_count=0,
        sl_mult_factor=trend_f["sl_mult_factor"],
        tp_mult_factor=trend_f["tp_mult_factor"],
    )
    plan_dip = rm.plan_long_entry(
        symbol="BTC/USDT",
        market_price=50000.0,
        atr=500.0,
        cash=10000.0,
        equity=10000.0,
        peak_equity=10000.0,
        day_start_equity=10000.0,
        open_positions_count=0,
        sl_mult_factor=dip_f["sl_mult_factor"],
        tp_mult_factor=dip_f["tp_mult_factor"],
    )
    assert plan_trend.approved and plan_dip.approved
    assert plan_trend.take_profit > plan_dip.take_profit

    df = generate_synthetic_ohlcv(bars=320, start_price=65000.0, timeframe="1h", seed=77)
    mgr = SignalModelManager(models_dir=tmp_path / "models", enable_ensemble_xgb=False)
    rep = run_walk_forward_backtest(
        model_manager=mgr,
        symbol="BTC/USDT",
        timeframe="1h",
        ohlcv_df=df,
        initial_capital=10000.0,
        n_splits=3,
        enable_regime_switching=True,
        enable_ev_gate=True,
        enable_kelly_sizing=True,
        enable_strategy_crew=True,
        enable_bayesian_fusion=True,
    )
    d = rep.to_dict()
    assert d["strategy_crew_enabled"] is True
    assert d["ev_gate_enabled"] is True
    assert d["kelly_sizing_enabled"] is True
    assert d["bayesian_fusion_enabled"] is True
    assert isinstance(d["strategy_breakdown"], list)
    assert isinstance(d["ev_blocked_count"], int)


@pytest.mark.asyncio
async def test_telemetry_sqlite_persistence_and_telegram_v73_commands(tmp_path):
    from bot.notifications.telegram_bot import TelegramCommandBot

    cfg = BotConfig(data_dir=tmp_path / "persist_data", auth_enabled=False)
    app1 = create_app(config=cfg, offline_mode=True, auth_enabled=False)
    eng1 = app1.state.engine
    eng1.funnel_tracker.begin_cycle()
    eng1.funnel_tracker.record_stage("scanned", 3)
    eng1.funnel_tracker.record_stage("ml_signal", 1)
    eng1.funnel_tracker.record_rejection("EV_GATE_BLOCKED")
    eng1.pipeline_tracker.update("VETTING", "OK", "BTC/USDT", "spread 0.02%")
    eng1._persist_quant_telemetry()

    # Boot a brand-new app instance on the same SQLite DB -> telemetry must survive restart
    app2 = create_app(config=cfg, offline_mode=True, auth_enabled=False)
    eng2 = app2.state.engine
    f2 = eng2.funnel_tracker.to_dict()
    assert f2["cycles_count"] == 1
    assert f2["rejections"]["EV_GATE_BLOCKED"] == 1
    p2 = {x["id"]: x for x in eng2.pipeline_tracker.to_list()}
    assert p2["VETTING"]["status"] == "OK"

    # Verify Telegram v7.3 commands (/crew, /funnel, /status)
    tg = TelegramCommandBot(bot_token="fake", allowed_chat_id="12345", enabled=True, engine=eng2)
    reply_crew = await tg.handle_text_command("12345", "/crew")
    assert reply_crew is not None and "STRATEGY CREW" in reply_crew and "Trend Rider" in reply_crew

    reply_funnel = await tg.handle_text_command("12345", "/funnel")
    assert reply_funnel is not None and "DECISION FUNNEL" in reply_funnel and "EV_GATE_BLOCKED=1" in reply_funnel

    reply_status = await tg.handle_text_command("12345", "/status")
    assert reply_status is not None and "ACTIVE" in reply_status


def test_monte_carlo_sample_paths_and_motion_ui(tmp_path):
    from bot.engine.quant_lab import run_monte_carlo_simulation

    trades = [
        {"realized_pnl": 140.0, "closed_at": "2026-12-01T01:00:00+00:00"},
        {"realized_pnl": -65.0, "closed_at": "2026-12-01T03:00:00+00:00"},
        {"realized_pnl": 210.0, "closed_at": "2026-12-01T06:00:00+00:00"},
        {"realized_pnl": 95.0, "closed_at": "2026-12-01T09:00:00+00:00"},
        {"realized_pnl": -40.0, "closed_at": "2026-12-01T12:00:00+00:00"},
    ]
    mc = run_monte_carlo_simulation(trades, initial_capital=10000.0, simulations=200)
    assert mc["available"] is True
    assert isinstance(mc["sample_paths"], list)
    assert 1 <= len(mc["sample_paths"]) <= 24
    assert len(mc["sample_paths"][0]) == len(mc["percentile_fan"])

    cfg = BotConfig(data_dir=tmp_path / "ui_motion", auth_enabled=False)
    app = create_app(config=cfg, offline_mode=True, auth_enabled=False)
    with TestClient(app) as client:
        html = client.get("/").text
        assert "btnMotionToggle" in html
        assert "liveCorrGraphWrap" in html
        assert "octaviq_motion_reduced" in html


@pytest.mark.asyncio
async def test_deterministic_gates_block_before_llm_quota(tmp_path, monkeypatch):
    from types import SimpleNamespace

    cfg = BotConfig(
        data_dir=tmp_path / "gate_order",
        auth_enabled=False,
        max_open_positions=1,
        watchlist="BTC/USDT",
    )
    app = create_app(config=cfg, offline_mode=True, auth_enabled=False)
    eng = app.state.engine

    # Seed 1 open position with wide SL/TP so it stays open across Step 1 and blocks BTC/USDT BEFORE LLM call
    eng.db.upsert_position(
        symbol="ETH/USDT",
        qty=1.0,
        entry_price=3000.0,
        stop_loss=100.0,
        take_profit=999999.0,
        tp1_price=999999.0,
        highest_price=3000.0,
        atr_at_entry=50.0,
    )

    llm_calls = []

    def _spy_validate(*args, **kwargs):
        llm_calls.append(kwargs.get("symbol"))
        raise AssertionError("LLM validator should NOT be called when slot/correlation/breaker blocks entry")

    monkeypatch.setattr(eng.gemini_validator, "validate_signal", _spy_validate)
    monkeypatch.setattr(
        eng.model_manager,
        "predict_latest",
        lambda sym, tf, df, auto_train=True: SimpleNamespace(
            prob_up=0.72,
            lgbm_prob=0.72,
            xgb_prob=0.72,
            ensemble_prob=0.72,
            meta_confidence=0.8,
            calibrated=True,
            regime="TRENDING_UP",
            active_strategy="TREND_FOLLOWING",
            regime_size_factor=1.0,
            effective_buy_threshold=0.55,
            effective_sell_threshold=0.42,
            signal="BUY",
            confidence=0.72,
            atr=500.0,
            price=65000.0,
            bar_timestamp=int(df["timestamp"].iloc[-1]),
            technicals={"close": 65000.0, "rsi_14": 58.0},
            model_metrics={"oos_roc_auc": 0.65, "oos_accuracy": 0.62, "usable_samples": 300},
        ),
    )

    res = await eng.run_cycle(symbols=["BTC/USDT"], log_neutral=False, force_ai=False)
    assert llm_calls == []
    assert any(e.get("action") == "RISK_BLOCKED" for e in res["events"])
    assert res["summary"]["quant_telemetry"]["funnel"]["rejections"].get("MAX_POSITIONS", 0) >= 1


def test_multi_asset_instrument_resolution_and_market_hours():
    from datetime import datetime, timezone
    from bot.data.instruments import is_market_open_utc, normalize_instrument_symbol, resolve_instrument

    assert normalize_instrument_symbol("btcusdt") == "BTC/USDT"
    assert normalize_instrument_symbol("eurusd=x") == "EUR/USD"
    assert normalize_instrument_symbol("xauusd") == "XAU/USD"
    assert normalize_instrument_symbol("bbca.jk") == "BBCA.JK"

    btc = resolve_instrument("BTC/USDT")
    paxg = resolve_instrument("PAXG/USDT")
    nvda = resolve_instrument("NVDA")
    spy = resolve_instrument("SPY")
    eur = resolve_instrument("EUR/USD")
    xau = resolve_instrument("XAU/USD")
    bbca = resolve_instrument("BBCA.JK")

    assert btc.provider == "ccxt" and btc.asset_class == "crypto" and btc.is_24_7 is True
    assert paxg.provider == "ccxt" and paxg.asset_class == "commodity" and paxg.is_24_7 is True
    assert nvda.provider == "yahoo" and nvda.asset_class == "equity" and nvda.quote_currency == "USD"
    assert spy.provider == "yahoo" and spy.asset_class == "etf" and spy.quote_currency == "USD"
    assert eur.provider == "yahoo" and eur.asset_class == "forex" and eur.yahoo_symbol == "EURUSD=X"
    assert xau.provider == "yahoo" and xau.asset_class == "commodity" and xau.yahoo_symbol == "GC=F"
    assert bbca.provider == "yahoo" and bbca.asset_class == "equity" and bbca.quote_currency == "IDR"

    sat_utc = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)
    assert is_market_open_utc(btc, sat_utc) is True
    assert is_market_open_utc(nvda, sat_utc) is False
    assert is_market_open_utc(eur, sat_utc) is False
    assert is_market_open_utc(bbca, sat_utc) is False


def test_yahoo_ohlcv_fx_sizing_and_ws_filtering(tmp_path, monkeypatch):
    from bot.data.market_data import MarketDataService
    from bot.data.ws_stream import ExchangeWebSocketStream
    from bot.risk.risk_manager import RiskManager, RiskParams

    db = Database(tmp_path / "multi_asset.db")
    mds = MarketDataService(db=db, offline_mode=False)

    def _fake_yahoo(yahoo_symbol: str, interval: str, range_str: str):
        base_px = 6000.0 if yahoo_symbol == "BBCA.JK" else 16000.0 if yahoo_symbol == "USDIDR=X" else 220.0
        ts = [1_700_000_000 + i * 3600 for i in range(40)]
        closes = [base_px if yahoo_symbol == "USDIDR=X" else base_px + (i % 5) * (base_px * 0.002) for i in range(40)]
        return {
            "chart": {
                "result": [
                    {
                        "meta": {"regularMarketPrice": closes[-1]},
                        "timestamp": ts,
                        "indicators": {
                            "quote": [
                                {
                                    "open": closes,
                                    "high": [c * 1.005 for c in closes],
                                    "low": [c * 0.995 for c in closes],
                                    "close": closes,
                                    "volume": [100000.0] * 40,
                                }
                            ]
                        },
                    }
                ]
            }
        }

    monkeypatch.setattr(MarketDataService, "_yahoo_chart_request", staticmethod(_fake_yahoo))

    df_idx = mds.fetch_ohlcv("BBCA.JK", timeframe="1h", limit=30)
    assert len(df_idx) == 30
    assert df_idx["close"].iloc[-1] > 5000.0
    fx = mds.get_quote_to_usd("BBCA.JK")
    assert abs(fx - (1.0 / 16000.0)) < 1e-7

    # Position sizing & realized PnL must settle accurately in USD for non-USD quoted equities
    rm = RiskManager(RiskParams(fee_rate=0.001, slippage_rate=0.0, enable_ev_gate=False))
    plan = rm.plan_long_entry(
        symbol="BBCA.JK",
        market_price=6000.0,
        atr=120.0,
        cash=10000.0,
        equity=10000.0,
        peak_equity=10000.0,
        day_start_equity=10000.0,
        open_positions_count=0,
        fx_rate=fx,
    )
    assert plan.approved is True
    assert 10.0 <= plan.notional <= 2500.0
    assert plan.qty > 100.0  # Hundreds of IDR shares, not fractional 0.04 shares!
    pnl_usd, pnl_pct = rm.compute_pnl(
        side="LONG",
        entry_price=6000.0,
        exit_price=6600.0,  # +10%
        qty=plan.qty,
        entry_fee=plan.fee,
        exit_fee=plan.fee,
        margin_used=plan.margin_required,
        fx_rate=fx,
    )
    assert 9.5 <= pnl_pct <= 10.2
    assert pnl_usd > 0.0

    # WS stream only subscribes to CCXT crypto pairs
    ws = ExchangeWebSocketStream(
        exchange_id="binance",
        symbols=["BTC/USDT", "NVDA", "EUR/USD", "XAU/USD", "BBCA.JK", "PAXG/USDT"],
    )
    assert ws.symbols == ["BTC/USDT", "PAXG/USDT"]


def test_api_multi_asset_presets_and_market_chart(tmp_path):
    from fastapi.testclient import TestClient

    cfg = BotConfig(data_dir=tmp_path / "api_multi", auth_enabled=False)
    app = create_app(config=cfg, offline_mode=True, auth_enabled=False)
    with TestClient(app) as client:
        presets_res = client.get("/api/instruments/presets")
        assert presets_res.status_code == 200
        preset_ids = {p["id"] for p in presets_res.json()["presets"]}
        assert {"crypto_core", "crypto_gold", "us_equities", "forex_commodities", "idx_bluechips", "all_weather"} <= preset_ids

        res_sym = client.get("/api/instruments/resolve?symbol=EUR/USD")
        assert res_sym.status_code == 200
        assert res_sym.json()["asset_class"] == "forex"
        assert res_sym.json()["yahoo_symbol"] == "EURUSD=X"

        upd = client.put(
            "/api/settings",
            json={"watchlist": ["BTC/USDT", "PAXG/USDT", "NVDA", "EUR/USD", "XAU/USD", "BBCA.JK"]},
        )
        assert upd.status_code == 200
        assert upd.json()["watchlist"] == ["BTC/USDT", "PAXG/USDT", "NVDA", "EUR/USD", "XAU/USD", "BBCA.JK"]

        for sym, expected_cls in [("NVDA", "equity"), ("EUR/USD", "forex"), ("XAU/USD", "commodity"), ("BBCA.JK", "equity")]:
            mkt = client.get(f"/api/market?symbol={sym}&limit=100")
            assert mkt.status_code == 200
            assert mkt.json()["instrument"]["asset_class"] == expected_cls
            assert len(mkt.json()["candles"]) >= 80


def test_settings_form_has_no_hidden_step_validation_trap():
    import re
    from decimal import Decimal
    from pathlib import Path

    html = Path("web/index.html").read_text(encoding="utf-8")
    assert 'id="settingsForm"' in html
    form_tag = re.search(r'<form[^>]*id="settingsForm"[^>]*>', html).group(0)
    assert "novalidate" in form_tag

    sec = html.split('id="settingsForm"')[1].split("</form>")[0]
    for m in re.finditer(r"<input\b([^>]+)>", sec):
        attrs = dict(re.findall(r'(\w+(?:-\w+)?)\s*=\s*"([^"]*)"', m.group(1)))
        if attrs.get("type") != "number":
            continue
        mn, mx, st, val = attrs.get("min"), attrs.get("max"), attrs.get("step"), attrs.get("value")
        if st and st != "any" and val is not None:
            base = Decimal(mn) if mn is not None else Decimal("0")
            assert (Decimal(val) - base) % Decimal(st) == 0, f"Step mismatch on {attrs.get('id')}"
        if mn is not None and val is not None:
            assert Decimal(val) >= Decimal(mn)
        if mx is not None and val is not None:
            assert Decimal(val) <= Decimal(mx)

    app_js = Path("web/static/app.js").read_text(encoding="utf-8")
    drift_block = app_js.split("function renderDriftOverview(drift)")[1].split("function renderModels(models)")[0]
    assert "s.quant_telemetry" not in drift_block


def test_manual_trade_ticket_preview_and_execute(tmp_path):
    from fastapi.testclient import TestClient

    cfg = BotConfig(data_dir=tmp_path / "manual_ticket", auth_enabled=False, market_type="spot", enable_short_selling=False)
    app = create_app(config=cfg, offline_mode=True, auth_enabled=False)
    with TestClient(app) as client:
        # 1. Dry-run preview must NOT open a position or touch cash
        prev = client.post(
            "/api/positions/open",
            json={"symbol": "BTC/USDT", "side": "LONG", "size_multiplier": 0.5, "dry_run": True},
        )
        assert prev.status_code == 200
        p_data = prev.json()
        assert p_data["dry_run"] is True
        assert p_data["stop_loss"] < p_data["entry_price"] < p_data["take_profit"]
        assert len(client.get("/api/positions").json()["positions"]) == 0

        # 2. SHORT rejected on spot-only mode
        bad_short = client.post(
            "/api/positions/open",
            json={"symbol": "BTC/USDT", "side": "SHORT", "size_multiplier": 0.5, "dry_run": False},
        )
        assert bad_short.status_code == 400

        # 3. Live execution opens position & deducts cash
        opened = client.post(
            "/api/positions/open",
            json={"symbol": "BTC/USDT", "side": "LONG", "size_multiplier": 0.5, "dry_run": False, "note": "Unit test"},
        )
        assert opened.status_code == 200
        o_data = opened.json()
        assert o_data["dry_run"] is False
        assert o_data["summary"]["open_positions_count"] == 1

        # 4. Non-crypto IDR stock opens safely on PAPER_LOCAL with FX-converted USD margin
        idx_open = client.post(
            "/api/positions/open",
            json={"symbol": "BBCA.JK", "side": "LONG", "size_multiplier": 0.5, "dry_run": False},
        )
        assert idx_open.status_code == 200
        idx_d = idx_open.json()
        assert idx_d["broker_mode"] == "PAPER_LOCAL"
        assert idx_d["quote_currency"] == "IDR"
        assert idx_d["qty"] > 50.0  # Hundreds of IDR shares for USD risk budget


def test_exchange_balance_sync_capital(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    cfg = BotConfig(
        data_dir=tmp_path / "ex_sync",
        auth_enabled=False,
        execution_mode="EXCHANGE_TESTNET",
        testnet_exchange="binance",
        binance_testnet_api_key="test_k",
        binance_testnet_api_secret="test_s",
    )
    app = create_app(config=cfg, offline_mode=True, auth_enabled=False)
    eng = app.state.engine
    eng.market_data.offline_mode = False
    monkeypatch.setattr(
        eng.broker,
        "test_testnet_connection",
        lambda: {
            "connected": True,
            "exchange": "binance",
            "market_type": "spot",
            "balances": {"USDT": {"total": 4321.50, "free": 4321.50}, "BTC": {"total": 0.05, "free": 0.05}},
        },
    )
    with TestClient(app) as client:
        res = client.post("/api/broker/sync-capital")
        assert res.status_code == 200
        body = res.json()
        assert body["synced"] is True
        assert body["usdt_total"] == 4321.5
        assert body["summary"]["cash"] == 4321.5
        assert body["summary"]["initial_capital"] == 4321.5
        assert body["summary"]["exchange_account"]["connected"] is True

        # Futures UTA open-position sync must subtract reserved margin to avoid equity double-counting
        eng.broker.market_type = "futures"
        eng.db.upsert_position(
            symbol="BTC/USDT",
            qty=0.02,
            entry_price=50000.0,
            stop_loss=48000.0,
            take_profit=54000.0,
            highest_price=50000.0,
            atr_at_entry=800.0,
            broker_mode="EXCHANGE_TESTNET",
            side="LONG",
            leverage=2,
            margin_used=500.0,
        )
        eng.last_prices["BTC/USDT"] = 50000.0
        res2 = client.post("/api/broker/sync-capital")
        assert res2.status_code == 200
        assert abs(res2.json()["summary"]["cash"] - (4321.5 - 500.0)) < 0.01
        assert abs(res2.json()["summary"]["equity"] - 4321.5) < 0.05


@pytest.mark.asyncio
async def test_telegram_extended_commands_close_preset_macro_retrain(tmp_path):
    cfg = BotConfig(data_dir=tmp_path / "tg_ext", auth_enabled=False, telegram_chat_id="12345")
    app = create_app(config=cfg, offline_mode=True, auth_enabled=False)
    eng = app.state.engine
    tg = eng.telegram_bot

    # Test /preset list & apply
    list_txt = await tg.handle_text_command("12345", "/preset")
    assert "all_weather" in list_txt and "idx_bluechips" in list_txt
    apply_txt = await tg.handle_text_command("12345", "/preset all_weather")
    assert "All-Weather Multi-Asset" in apply_txt
    assert "NVDA" in eng.config.watchlist_symbols

    # Test /macro
    macro_txt = await tg.handle_text_command("12345", "/macro")
    assert "MACRO CALENDAR" in macro_txt

    # Open a manual position and test /close
    await eng.manual_open_position("BTC/USDT", side="LONG", size_multiplier=0.5, dry_run=False)
    assert len(eng.db.get_positions()) == 1
    close_txt = await tg.handle_text_command("12345", "/close BTC/USDT")
    assert "CLOSED BTC/USDT" in close_txt
    assert len(eng.db.get_positions()) == 0


def test_macro_calendar_guard_and_ui_hooks(tmp_path):
    from datetime import datetime, timezone
    from fastapi.testclient import TestClient
    from bot.quant.macro_calendar import evaluate_macro_event_guard

    # Exact custom event in 10 minutes -> must block
    now = datetime(2026, 12, 22, 14, 50, tzinfo=timezone.utc)
    custom = [{"name": "Custom CPI Flash", "timestamp_utc": "2026-12-22T15:00:00+00:00", "region": "US"}]
    blocked = evaluate_macro_event_guard("BTC/USDT", now_utc=now, enabled=True, blackout_minutes=30, custom_events=custom)
    assert blocked.allowed is False
    assert blocked.active_event["name"] == "Custom CPI Flash"
    assert blocked.sl_tighten_factor < 1.0

    # 45 minutes before -> allowed with tightened SL
    approaching = evaluate_macro_event_guard(
        "EUR/USD",
        now_utc=datetime(2026, 12, 22, 14, 15, tzinfo=timezone.utc),
        enabled=True,
        blackout_minutes=30,
        custom_events=custom,
    )
    assert approaching.allowed is True
    assert approaching.sl_tighten_factor == 0.85

    cfg = BotConfig(data_dir=tmp_path / "macro_api", auth_enabled=False)
    app = create_app(config=cfg, offline_mode=True, auth_enabled=False)
    with TestClient(app) as client:
        r = client.get("/api/macro/calendar?symbol=NVDA")
        assert r.status_code == 200
        assert "upcoming_events" in r.json()
        html = client.get("/").text
        for hook in ("manualTradeTicket", "liveOpsBar", "liveAiCooldownStrip", "liveMacroPill", "pfPresetStrip", "setMacroGuard"):
            assert hook in html


def test_fx_aware_backtester_idr_equity():
    import numpy as np
    import pandas as pd
    from bot.data.market_data import generate_synthetic_ohlcv
    from bot.engine.backtester import simulate_oos_backtest
    from bot.features.indicators import build_feature_frame
    from bot.risk.risk_manager import RiskParams

    df = generate_synthetic_ohlcv(bars=360, start_price=6000.0, timeframe="1h", seed=7)
    feat = build_feature_frame(df)
    probs = pd.Series(np.nan, index=feat.index, dtype=float)
    # Deterministic alternating signals in OOS tail
    for idx in range(220, len(feat)):
        probs.iloc[idx] = 0.65 if (idx // 10) % 2 == 0 else 0.35

    rep = simulate_oos_backtest(
        symbol="BBCA.JK",
        timeframe="1h",
        featured_df=feat,
        oos_probabilities=probs,
        initial_capital=10000.0,
        risk_params=RiskParams(fee_rate=0.001, slippage_rate=0.0005),
        fx_rate=1.0 / 16000.0,
    )
    assert rep.total_trades >= 1
    assert 5000.0 <= rep.final_equity <= 20000.0
    assert all(t["qty"] > 50.0 for t in rep.trades)


def test_bybit_futures_symbol_mapping_and_unfilled_ioc_protection():
    from bot.broker.execution import ExecutionBroker

    class FakeBybitFutures:
        markets = {"BTC/USDT:USDT": {"limits": {"amount": {"min": 0.001}, "cost": {"min": 5.0}}}}

        def __init__(self, fill_ioc=True, fail_close=False):
            self.created = []
            self.fill_ioc = fill_ioc
            self.fail_close = fail_close

        def fetch_order_book(self, sym, depth=5):
            return {"bids": [[50000.0, 2.0]], "asks": [[50001.0, 2.0]]}

        def create_order(self, sym, ord_type, side, amount, price=None, params=None):
            self.created.append((sym, ord_type, side, amount, params))
            if self.fail_close and side == "sell":
                raise RuntimeError('bybit {"retCode":170131,"retMsg":"Insufficient balance."}')
            if params and params.get("timeInForce") == "PostOnly":
                raise RuntimeError("postonly rejected")
            if params and params.get("timeInForce") == "GTC":
                return {"id": "ord_gtc_1", "status": "open", "filled": 0.0, "amount": amount, "average": 50000.0}
            if params and params.get("timeInForce") == "IOC":
                return {
                    "id": "ord_ioc_1",
                    "status": "closed" if self.fill_ioc else "canceled",
                    "filled": amount if self.fill_ioc else 0.0,
                    "amount": amount,
                    "average": 50001.0,
                }
            return {"id": "ord_std_1", "status": "closed", "filled": amount, "amount": amount, "average": 50001.0}

        def fetch_positions(self, symbols=None):
            return [{"symbol": "BTC/USDT:USDT", "contracts": 0.0, "info": {"size": "0"}}]

    # 1. Futures must route BTC/USDT -> BTC/USDT:USDT and reject explicit filled=0.0 IOC
    fake_unfilled = FakeBybitFutures(fill_ioc=False)
    broker = ExecutionBroker(
        mode="EXCHANGE_TESTNET",
        testnet_exchange="bybit",
        api_key="k",
        api_secret="s",
        market_type="futures",
        order_type="SMART_MAKER",
        enable_exchange_native_sl_tp=False,
        injected_client=fake_unfilled,
        smart_maker_wait_sec=0.0,
    )
    with pytest.raises(RuntimeError, match="filled=0"):
        broker.execute_entry("LONG", "BTC/USDT", 0.02, 50000.0, 50000.0, 0.5, 0.1)
    assert any(c[0] == "BTC/USDT:USDT" for c in fake_unfilled.created)

    # 2. Closing a stale phantom position when exchange confirms 0 contracts must settle cleanly
    fake_phantom = FakeBybitFutures(fail_close=True)
    broker2 = ExecutionBroker(
        mode="EXCHANGE_TESTNET",
        testnet_exchange="bybit",
        api_key="k",
        api_secret="s",
        market_type="futures",
        order_type="LIMIT_IOC",
        enable_exchange_native_sl_tp=False,
        injected_client=fake_phantom,
    )
    res = broker2.execute_exit("LONG", "BTC/USDT", 0.02, 50000.0, 50000.0, 0.5, 0.1)
    assert res.status == "PHANTOM_SYNC_CLOSED"


def test_audit_fixes_derivatives_keys_directional_heat_bybit_sl_reconcile_and_user_ws(tmp_path):
    from bot.ai.gemini_validator import _classify_cooldown_seconds
    from bot.broker.execution import ExecutionBroker
    from bot.data.derivatives import DerivativesDataService
    from bot.data.user_ws_stream import parse_bybit_private_event
    from bot.quant import VettingThresholds, evaluate_pre_trade_vetting, select_crew_strategy
    from bot.risk.risk_manager import RiskManager, RiskParams

    # 1. Derivatives live snapshot includes canonical decimal keys for Bayesian/Vetting/Crew
    db = Database(tmp_path / "audit_deriv.db")
    ds = DerivativesDataService(db=db, offline_mode=True)
    snap = ds.fetch_live_snapshot("BTC/USDT", "1h")
    assert snap["funding_rate"] == 0.0001
    assert snap["oi_change_24h"] == 0.0185
    assert snap["fear_greed_index"] == 52

    # Vetting and Crew also respect percentage-only legacy dicts defensively
    vet_block = evaluate_pre_trade_vetting(
        "BTC/USDT",
        "LONG",
        derivatives={"funding_rate_pct": 0.25},
        thresholds=VettingThresholds(max_abs_funding_rate=0.0015),
    )
    assert vet_block.passed is False
    crew = select_crew_strategy("SIDEWAYS", "BUY", derivatives={"funding_rate_pct": -0.08, "fear_greed_value": 18})
    assert crew.strategy_id == "DERIVATIVES_CONTRARIAN"

    # 2. Profitable trailing stops locked past entry must contribute 0 risk heat
    rm = RiskManager(RiskParams(max_portfolio_heat_pct=0.05))
    heat_res = rm.evaluate_correlation_and_heat(
        candidate_symbol="SOL/USDT",
        candidate_side="LONG",
        candidate_returns=None,
        open_positions=[
            {"symbol": "BTC/USDT", "side": "LONG", "qty": 1.0, "entry_price": 50000.0, "stop_loss": 55000.0},
            {"symbol": "ETH/USDT", "side": "SHORT", "qty": 10.0, "entry_price": 3000.0, "stop_loss": 2600.0},
        ],
        returns_by_symbol={},
        equity=10000.0,
    )
    assert heat_res.allowed is True
    assert heat_res.portfolio_heat_pct == 0.0

    # 3. Bybit Futures native SL passes triggerDirection (2=falling LONG, 1=rising SHORT) & price=None
    class FakeBybitSL:
        markets = {"BTC/USDT:USDT": {"limits": {"amount": {"min": 0.001}}}}

        def __init__(self, open_positions=None):
            self.sl_calls = []
            self._open_positions = open_positions if open_positions is not None else []

        def create_order(self, sym, ord_type, side, qty, price, params):
            self.sl_calls.append((sym, ord_type, side, qty, price, params))
            return {"id": f"sl_{len(self.sl_calls)}"}

        def fetch_balance(self):
            return {"total": {"USDT": 10000.0}, "free": {"USDT": 9000.0}}

        def fetch_open_orders(self, sym):
            return []

        def fetch_positions(self, symbols=None):
            assert symbols is None  # Bybit must call without multi-symbol array
            return list(self._open_positions)

    fake_bybit = FakeBybitSL(open_positions=[{"symbol": "BTC/USDT:USDT", "contracts": 0.03}])
    br_bybit = ExecutionBroker(
        mode="EXCHANGE_TESTNET",
        testnet_exchange="bybit",
        api_key="k",
        api_secret="s",
        market_type="futures",
        enable_exchange_native_sl_tp=True,
        injected_client=fake_bybit,
    )
    p_long = br_bybit.place_protective_orders("BTC/USDT", 0.03, 48000.0, pos_side="LONG")
    p_short = br_bybit.place_protective_orders("BTC/USDT", 0.03, 52000.0, pos_side="SHORT")
    assert p_long["sl_order_id"] == "sl_1" and p_short["sl_order_id"] == "sl_2"
    assert fake_bybit.sl_calls[0][0] == "BTC/USDT:USDT"
    assert fake_bybit.sl_calls[0][1] == "market" and fake_bybit.sl_calls[0][4] is None
    assert fake_bybit.sl_calls[0][5]["triggerDirection"] == 2
    assert fake_bybit.sl_calls[1][5]["triggerDirection"] == 1

    # 4. Reconcile Futures normalizes BTC/USDT:USDT -> BTC/USDT and detects full external closure when []
    rec_ok = br_bybit.reconcile_portfolio(
        [{"symbol": "BTC/USDT", "side": "LONG", "qty": 0.03, "sl_order_id": "sl_1"}], 9000.0
    )
    assert rec_ok.closed_externally == []
    fake_bybit._open_positions = []
    rec_closed = br_bybit.reconcile_portfolio(
        [{"symbol": "BTC/USDT", "side": "LONG", "qty": 0.03, "sl_order_id": "sl_1"}], 9000.0
    )
    assert len(rec_closed.closed_externally) == 1

    # 5. Bybit User WS parser handles :USDT, stopOrderType=StopLoss, and cumulative orderQty on final fill
    evs = parse_bybit_private_event(
        {
            "topic": "execution",
            "data": [
                {
                    "symbol": "BTC/USDT:USDT",
                    "side": "Sell",
                    "orderId": "o1",
                    "orderType": "Market",
                    "stopOrderType": "StopLoss",
                    "orderQty": "0.03",
                    "execQty": "0.01",
                    "leavesQty": "0",
                    "execPrice": "48000",
                }
            ],
        }
    )
    assert len(evs) == 1
    assert evs[0].symbol == "BTC/USDT"
    assert evs[0].order_type == "STOPLOSS"
    assert evs[0].filled_qty == 0.03

    # 6. HTTP 404 model_not_found receives long 30-min cooldown instead of 45s spam
    assert _classify_cooldown_seconds(RuntimeError("HTTP 404: model_not_found")) == 1800.0


def test_atomic_sqlite_backup_script_integrity_and_retention(tmp_path):
    import gzip
    import sqlite3
    from deploy.backup_db import backup_sqlite_database

    db_path = tmp_path / "trading_bot.db"
    db = Database(db_path)
    db.update_account_state(cash=45.0, equity=45.0)

    out_dir = tmp_path / "backups"
    # Create 4 fake older backups + 1 live backup and enforce keep=3
    out_dir.mkdir(parents=True, exist_ok=True)
    for ts in ("20260101_030000", "20260102_030000", "20260103_030000"):
        (out_dir / f"trading_bot_{ts}.db.gz").write_bytes(b"old")

    bk = backup_sqlite_database(db_path, out_dir, keep=3, compress=True)
    assert bk.exists() and bk.suffix == ".gz"
    remaining = sorted(out_dir.glob("trading_bot_*.db.gz"))
    assert len(remaining) == 3
    assert bk in remaining

    # Decompress and confirm SQLite integrity + state row survived
    restored = tmp_path / "restored.db"
    with gzip.open(bk, "rb") as f_in:
        restored.write_bytes(f_in.read())
    conn = sqlite3.connect(str(restored))
    try:
        assert conn.execute("PRAGMA integrity_check;").fetchone()[0] == "ok"
        cash_val = conn.execute("SELECT cash FROM account_state LIMIT 1;").fetchone()[0]
        assert float(cash_val) == 45.0
    finally:
        conn.close()


def test_binance_futures_testnet_uses_enable_demo_trading():
    from bot.broker.execution import ExecutionBroker

    br = ExecutionBroker(
        mode="EXCHANGE_TESTNET",
        testnet_exchange="binance",
        api_key="test_key",
        api_secret="test_secret",
        market_type="futures",
    )
    client = br._get_exchange_client()
    api_urls = str(client.urls.get("api", "")).lower()
    assert "demo-fapi.binance.com" in api_urls
    assert getattr(client, "enableDemoTrading", False) or "demo-fapi" in api_urls


def test_section_a_five_new_crew_strategies_and_post_macro(tmp_path):
    from datetime import datetime, timedelta, timezone
    from bot.quant import CREW_DEFINITIONS, evaluate_macro_event_guard, get_crew_sl_tp_factors
    from bot.quant.macro_calendar import find_post_macro_event, generate_recurring_macro_events

    # 0. Sleeve weights across all 9 strategies must sum cleanly to 1.00
    assert len(CREW_DEFINITIONS) == 9
    assert sum(m["sleeve_weight"] for m in CREW_DEFINITIONS.values()) == pytest.approx(1.0, abs=1e-6)

    # 1. COMPRESSION_BREAKOUT: tight BB + quiet realized vol + volume/OI buildup in SIDEWAYS
    c_comp = select_crew_strategy(
        regime="SIDEWAYS",
        signal="BUY",
        derivatives={"funding_rate": 0.0001, "oi_change_24h": 0.025, "fear_greed_index": 50.0},
        technicals={"bb_width": 0.021, "vol_regime_ratio": 0.68, "vol_zscore_20": 0.9},
        enabled=True,
    )
    assert c_comp.strategy_id == "COMPRESSION_BREAKOUT"
    assert c_comp.tp_mult_factor == pytest.approx(1.50)

    # 2. MTF_CONFLUENCE: TRENDING_UP with 4x + 16x alignment + high efficiency ratio
    c_mtf = select_crew_strategy(
        regime="TRENDING_UP",
        signal="BUY",
        technicals={
            "bb_width": 0.055,
            "vol_regime_ratio": 1.05,
            "mtf_4x_ema_trend": 0.008,
            "mtf_16x_ema_trend": 0.012,
            "efficiency_ratio_14": 0.56,
        },
        enabled=True,
    )
    assert c_mtf.strategy_id == "MTF_CONFLUENCE"
    assert c_mtf.size_multiplier > 1.0

    # Also verifies summarize_latest_technicals alias keys (mtf_trend_bps + efficiency_ratio)
    c_mtf_short = select_crew_strategy(
        regime="TRENDING_DOWN",
        signal="SELL",
        technicals={
            "mtf_trend_bps": -75.0,
            "mtf_16x_ema_trend": -0.010,
            "efficiency_ratio": 0.48,
        },
        enabled=True,
    )
    assert c_mtf_short.strategy_id == "MTF_CONFLUENCE"

    # 3. RELATIVE_ALPHA: coin strongly outperforming/lagging BTC
    c_rel = select_crew_strategy(
        regime="SIDEWAYS",
        signal="BUY",
        technicals={"btc_rel_strength_12": 0.026},
        enabled=True,
    )
    assert c_rel.strategy_id == "RELATIVE_ALPHA"

    # 4. ORDERFLOW_OBI: strong orderbook depth imbalance + tight spread
    c_obi = select_crew_strategy(
        regime="SIDEWAYS",
        signal="SELL",
        orderbook={"obi": -0.45, "spread_pct": 0.0005},
        enabled=True,
    )
    assert c_obi.strategy_id == "ORDERFLOW_OBI"
    assert get_crew_sl_tp_factors("ORDERFLOW_OBI")["sl_mult_factor"] == pytest.approx(0.80)

    # 5. POST_MACRO_DRIFT: blackout lifted (75 mins after recurring FOMC/CPI/NFP)
    events = generate_recurring_macro_events(datetime(2026, 12, 5, tzinfo=timezone.utc), months_ahead=1)
    us_ev = next(e for e in events if e.region == "US")
    post_dt = us_ev.timestamp_utc + timedelta(minutes=75)
    guard_post = evaluate_macro_event_guard("BTC/USDT", now_utc=post_dt, enabled=True, blackout_minutes=30)
    assert guard_post.allowed is True
    assert guard_post.post_event is not None and guard_post.post_event["minutes_since"] == pytest.approx(75.0)
    c_macro = select_crew_strategy(
        regime="TRENDING_UP",
        signal="BUY",
        macro_post_event=guard_post.post_event,
        enabled=True,
    )
    assert c_macro.strategy_id == "POST_MACRO_DRIFT"
    # Blackout inside +-30m should NOT tag post_event
    assert find_post_macro_event("BTC/USDT", us_ev.timestamp_utc + timedelta(minutes=10), events=events) is None

    # 6. Auto-pause/throttle still isolates per new strategy_id
    p_trades = [{"strategy_id": "COMPRESSION_BREAKOUT", "realized_pnl": -10.0} for _ in range(4)]
    c_paused = select_crew_strategy(
        regime="SIDEWAYS",
        signal="BUY",
        technicals={"bb_width": 0.020, "vol_regime_ratio": 0.65, "vol_zscore_20": 1.1},
        all_trades=p_trades,
        enabled=True,
    )
    assert c_paused.strategy_id == "COMPRESSION_BREAKOUT"
    assert c_paused.status == "PAUSED" and c_paused.allowed is False


@pytest.mark.asyncio
async def test_pro_broker_ws_l2_orderbook_recent_trades_and_focus():
    from bot.data.ws_stream import ExchangeWebSocketStream

    ob_events = []
    tr_events = []
    tick_events = []

    async def on_ob(sym, ob):
        ob_events.append((sym, ob))

    async def on_tr(sym, tr):
        tr_events.append((sym, tr))

    async def on_tk(sym, px, chg, ts):
        tick_events.append((sym, px, chg))

    ws = ExchangeWebSocketStream(
        exchange_id="bybit",
        symbols=["BTC/USDT"],
        on_tick=on_tk,
        on_orderbook=on_ob,
        on_trade=on_tr,
        throttle_sec=0.0,
        depth_throttle_sec=0.0,
        trade_throttle_sec=0.0,
    )
    # 1. Bybit L2 snapshot + delta update & deletion + crossed-book cleanup
    await ws._process_bybit_message(
        {
            "topic": "orderbook.50.BTCUSDT",
            "type": "snapshot",
            "data": {
                "s": "BTCUSDT",
                "b": [["65000.0", "1.5"], ["64999.0", "2.0"]],
                "a": [["65002.0", "1.0"], ["65005.0", "3.0"]],
            },
        }
    )
    snap = ws.get_orderbook("BTC/USDT", depth=5)
    assert snap is not None
    assert snap["best_bid"] == 65000.0 and snap["best_ask"] == 65002.0
    await ws._process_bybit_message(
        {
            "topic": "orderbook.50.BTCUSDT",
            "type": "delta",
            "data": {"s": "BTCUSDT", "b": [["64999.0", "0"], ["65000.5", "2.2"]], "a": [["65001.5", "0.8"]]},
        }
    )
    snap2 = ws.get_orderbook("BTC/USDT", depth=5)
    assert snap2 is not None
    assert snap2["best_bid"] == 65000.5 and snap2["best_ask"] == 65001.5
    assert all(lv["price"] != 64999.0 for lv in snap2["bids"])

    # 2. Bybit publicTrade
    await ws._process_bybit_message(
        {
            "topic": "publicTrade.BTCUSDT",
            "data": [{"T": 1700000000500, "s": "BTCUSDT", "S": "Buy", "v": "0.25", "p": "65001.5", "i": "t1"}],
        }
    )
    trades = ws.get_recent_trades("BTC/USDT", limit=10)
    assert len(trades) == 1 and trades[0]["side"] == "BUY" and trades[0]["qty"] == 0.25

    # 3. Binance @depth10 + @trade (m=True -> maker is buyer -> taker SELL) + @miniTicker 24h stats
    ws.set_focus_symbol("ETH/USDT")
    await ws._process_binance_message(
        {
            "stream": "ethusdt@depth10@100ms",
            "data": {"bids": [["3200.0", "5.0"]], "asks": [["3201.0", "4.0"]]},
        }
    )
    await ws._process_binance_message(
        {
            "stream": "ethusdt@trade",
            "data": {"e": "trade", "s": "ETHUSDT", "p": "3200.5", "q": "1.2", "T": 1700000001000, "m": True, "t": 99},
        }
    )
    await ws._process_binance_message(
        {
            "stream": "ethusdt@miniTicker",
            "data": {"s": "ETHUSDT", "c": "3205.0", "o": "3100.0", "h": "3250.0", "l": "3080.0", "q": "125000000"},
        }
    )
    eth_ob = ws.get_orderbook("ETH/USDT", depth=5)
    assert eth_ob is not None and eth_ob["best_bid"] == 3200.0
    eth_tr = ws.get_recent_trades("ETH/USDT", limit=5)
    assert eth_tr and eth_tr[0]["side"] == "SELL"
    eth_st = ws.get_ticker_stats("ETH/USDT")
    assert eth_st is not None and eth_st["high_24h"] == 3250.0 and eth_st["volume_24h_usd"] == 125000000.0


def test_pro_broker_1s_to_1M_timeframes_limit_open_and_partial_close_api(tmp_path):
    from bot.data.market_data import TIMEFRAME_MS

    for tf in ("1s", "1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h", "6h", "12h", "1d", "3d", "1w", "1M"):
        assert tf in TIMEFRAME_MS

    cfg = BotConfig(data_dir=tmp_path / "pro_broker_db", auth_enabled=False, min_order_notional=10.0)
    app = create_app(config=cfg, offline_mode=True, auth_enabled=False)
    with TestClient(app) as client:
        # 1. /api/market supports 1s, recent_trades, bbUpper/bbLower, and ticker_24h
        mkt_1s = client.get("/api/market?symbol=BTC/USDT&timeframe=1s&limit=100")
        assert mkt_1s.status_code == 200
        body = mkt_1s.json()
        assert body["timeframe"] == "1s"
        assert len(body["candles"]) == 100
        assert "bbUpper" in body and "bbLower" in body
        assert len(body["recent_trades"]) >= 5
        assert "high_24h" in body["ticker_24h"]

        # 2. Dedicated /api/market/trades endpoint
        tr_res = client.get("/api/market/trades?symbol=BTC/USDT&limit=15")
        assert tr_res.status_code == 200
        assert len(tr_res.json()["trades"]) == 15

        # 3. Manual LIMIT dry-run preview & execution + 50% partial close + 100% close
        px = float(body["candles"][-1]["close"])
        lim_px = round(px * 0.999, 2)
        prev = client.post(
            "/api/positions/open",
            json={"symbol": "BTC/USDT", "side": "LONG", "size_multiplier": 1.0, "order_mode": "LIMIT", "limit_price": lim_px, "dry_run": True},
        )
        assert prev.status_code == 200
        assert prev.json()["entry_price"] == pytest.approx(lim_px, rel=1e-4)
        assert prev.json()["order_mode"] == "LIMIT"

        opened = client.post(
            "/api/positions/open",
            json={"symbol": "BTC/USDT", "side": "LONG", "size_multiplier": 1.0, "order_mode": "LIMIT", "limit_price": lim_px, "dry_run": False},
        )
        assert opened.status_code == 200
        orig_qty = float(opened.json()["qty"])

        part = client.post("/api/positions/BTC%2FUSDT/close", json={"close_ratio": 0.5})
        assert part.status_code == 200
        p_trade = part.json()["trade"]
        assert p_trade["reason"] == "PARTIAL_MANUAL"
        assert float(p_trade["remaining_qty"]) == pytest.approx(orig_qty * 0.5, rel=1e-3)

        full = client.post("/api/positions/BTC%2FUSDT/close")
        assert full.status_code == 200
        assert len(full.json()["summary"]["positions"]) == 0


def test_fase1_position_modify_sl_tp_breakeven_and_readiness_gate(tmp_path):
    from datetime import datetime, timezone

    cfg = BotConfig(
        data_dir=tmp_path / "f1_db",
        auth_enabled=False,
        min_order_notional=10.0,
        enable_exchange_native_sl_tp=True,
    )
    app = create_app(config=cfg, offline_mode=True, auth_enabled=False)
    with TestClient(app) as client:
        opened = client.post(
            "/api/positions/open",
            json={"symbol": "BTC/USDT", "side": "LONG", "size_multiplier": 1.0, "order_mode": "MARKET"},
        )
        assert opened.status_code == 200
        entry_px = float(opened.json()["entry_price"])
        mark_px = float(app.state.engine.last_prices.get("BTC/USDT") or entry_px)

        # Invalid SL >= current price rejected
        bad = client.patch(
            "/api/positions/BTC%2FUSDT",
            json={"stop_loss": round(mark_px * 1.15, 2), "take_profit": round(mark_px * 1.30, 2)},
        )
        assert bad.status_code == 400

        # Valid custom SL/TP edit succeeds
        new_sl = round(mark_px * 0.96, 2)
        new_tp = round(mark_px * 1.12, 2)
        ok_edit = client.patch(
            "/api/positions/BTC%2FUSDT",
            json={"stop_loss": new_sl, "take_profit": new_tp},
        )
        assert ok_edit.status_code == 200
        assert ok_edit.json()["stop_loss"] == pytest.approx(new_sl, rel=1e-4)
        assert ok_edit.json()["take_profit"] == pytest.approx(new_tp, rel=1e-4)

        # Simulate favorable move +2.5%, then Lock Break-Even moves SL cleanly above entry
        engine = app.state.engine
        engine.last_prices["BTC/USDT"] = entry_px * 1.025
        be_res = client.patch("/api/positions/BTC%2FUSDT", json={"move_to_breakeven": True})
        assert be_res.status_code == 200
        assert be_res.json()["stop_loss"] > entry_px

        # Pre-Live Readiness Gate reflects Testnet trades & .db.gz backups accurately
        db = app.state.db
        for i in range(20):
            db.insert_trade(
                symbol="SOL/USDT",
                side="LONG",
                qty=1.0,
                entry_price=100.0,
                exit_price=102.0,
                fee=0.2,
                slippage_cost=0.05,
                realized_pnl=1.75 if i % 3 != 0 else -0.60,
                realized_pnl_pct=1.75 if i % 3 != 0 else -0.60,
                reason="TAKE_PROFIT",
                opened_at=datetime.now(timezone.utc).isoformat(),
                broker_mode="EXCHANGE_TESTNET",
                order_type="SMART_MAKER",
                maker_filled=(i % 2 == 0),
                expected_price=100.1,
                spread_pct=0.0005,
            )
        cfg.backups_dir.mkdir(parents=True, exist_ok=True)
        (cfg.backups_dir / "trading_bot_20261205_031502.db.gz").write_bytes(b"gz")

        rd = client.get("/api/ops/readiness").json()
        assert rd["testnet_closed_trades"] >= 20
        assert rd["testnet_profit_factor"] >= 1.0
        checks_by_id = {c["id"]: c for c in rd["checks"]}
        assert checks_by_id["testnet_trades"]["passed"] is True
        assert checks_by_id["testnet_pf"]["passed"] is True
        assert checks_by_id["daily_backup"]["passed"] is True
        assert checks_by_id["native_sl"]["passed"] is True


def test_fase1_ai_runtime_demotion_and_probe_model_suggestion(tmp_path):
    import json as _json
    import httpx as _httpx
    from types import SimpleNamespace
    from bot.ai.gemini_validator import GeminiTradeValidator

    def _handler(req: _httpx.Request) -> _httpx.Response:
        url = str(req.url)
        if "api.groq.com" in url and url.endswith("/chat/completions"):
            return _httpx.Response(
                404,
                json={"error": {"message": "The model `bad-model` does not exist", "code": "model_not_found"}},
            )
        if "api.groq.com" in url and url.endswith("/models"):
            return _httpx.Response(200, json={"data": [{"id": "llama-3.1-8b-instant"}]})
        if "openrouter.ai" in url and url.endswith("/chat/completions"):
            return _httpx.Response(404, json={"error": {"message": "No endpoints found (unavailable for free)"}})
        if "openrouter.ai" in url and url.endswith("/models"):
            return _httpx.Response(
                200,
                json={"data": [{"id": "meta-llama/llama-3.3-70b-instruct:free"}]},
            )
        if "api.deepseek.com" in url:
            return _httpx.Response(200, json={
                "model": "deepseek-chat",
                "choices": [{"message": {"content": _json.dumps({
                    "decision": "APPROVE",
                    "sentiment_score": 0.4,
                    "confidence": 0.8,
                    "size_multiplier": 1.0,
                    "market_regime": "TRENDING_UP",
                    "key_catalysts": ["Probe"],
                    "reasoning": "DeepSeek probe OK.",
                })}}],
            })
        return _httpx.Response(500, text="unexpected")

    transport = _httpx.MockTransport(_handler)
    mock_http = _httpx.Client(transport=transport)
    val = GeminiTradeValidator(
        provider_order=["groq", "openrouter", "deepseek"],
        groq_api_key="gsk_test",
        groq_model="bad-model",
        openrouter_api_key="sk-or-v1-test",
        openrouter_model="stale:free",
        deepseek_api_key="sk-ds-test",
        http_client=mock_http,
    )
    report = val.probe_configured_providers()
    by_p = {r["provider"]: r for r in report["results"]}
    assert by_p["groq"]["ok"] is False
    assert by_p["groq"]["suggested_model"] == "llama-3.1-8b-instant"
    assert by_p["openrouter"]["ok"] is False
    assert by_p["openrouter"]["suggested_model"] == "meta-llama/llama-3.3-70b-instruct:free"
    assert by_p["deepseek"]["ok"] is True
    # Proven healthy DeepSeek must be promoted ahead of demoted 404 providers!
    assert report["runtime_order"][0] == "deepseek"
    assert report["runtime_order"].index("groq") > 0
    st = val.get_providers_status()
    st_by_p = {p["provider"]: p for p in st["providers"]}
    assert st_by_p["groq"]["demoted"] is True
    assert st_by_p["deepseek"]["demoted"] is False

    # Test FastAPI endpoint POST /api/ai/probe works cleanly
    cfg = BotConfig(data_dir=tmp_path / "ai_probe_db", auth_enabled=False)
    app = create_app(config=cfg, offline_mode=True, auth_enabled=False)
    app.state.gemini_validator.reconfigure(
        provider_order=["groq", "deepseek"],
        groq_api_key="gsk_test",
        groq_model="bad-model",
        deepseek_api_key="sk-ds-test",
    )
    app.state.gemini_validator._injected_http = mock_http
    with TestClient(app) as client:
        res = client.post("/api/ai/probe")
        assert res.status_code == 200
        assert res.json()["runtime_order"][0] == "deepseek"


def test_fase2_limit_gtc_open_orders_cancel_promotion_and_price_alerts(tmp_path):
    cfg = BotConfig(data_dir=tmp_path / "f2_db", auth_enabled=False, min_order_notional=10.0)
    app = create_app(config=cfg, offline_mode=True, auth_enabled=False)
    with TestClient(app) as client:
        live_px = app.state.engine.market_data.fetch_ticker_price("BTC/USDT")
        below_px = round(live_px * 0.94, 2)

        # 1. Place resting Limit GTC LONG below market
        init_cash = client.get("/api/status").json()["cash"]
        res_gtc = client.post(
            "/api/positions/open",
            json={
                "symbol": "BTC/USDT",
                "side": "LONG",
                "size_multiplier": 0.5,
                "order_mode": "LIMIT_GTC",
                "limit_price": below_px,
            },
        )
        assert res_gtc.status_code == 200
        body = res_gtc.json()
        assert body["resting"] is True
        assert body["order_status"] == "OPEN"
        cid = body["client_order_id"]

        # Reserved margin is locked from cash but Equity must NOT report fake drawdown
        summary_after = body["summary"]
        assert len(summary_after["open_orders"]) == 1
        assert summary_after["cash"] < init_cash
        assert summary_after["equity"] == pytest.approx(init_cash, abs=0.2)

        # Cancel GTC refunds margin cleanly back to cash
        del_res = client.delete(f"/api/orders/{cid}")
        assert del_res.status_code == 200
        assert del_res.json()["summary"]["cash"] == pytest.approx(init_cash, abs=0.2)
        assert len(client.get("/api/orders").json()["orders"]) == 0

        # Place second GTC and trigger paper WS fill promotion when price dips <= limit_price
        res_gtc2 = client.post(
            "/api/positions/open",
            json={
                "symbol": "BTC/USDT",
                "side": "LONG",
                "size_multiplier": 0.5,
                "order_mode": "LIMIT_GTC",
                "limit_price": below_px,
            },
        ).json()
        cid2 = res_gtc2["client_order_id"]

        # Price Alert creation & tick evaluation
        al_res = client.post(
            "/api/alerts",
            json={"symbol": "BTC/USDT", "condition": "BELOW", "target_price": round(below_px * 1.01, 2), "note": "Buy dip alert"},
        )
        assert al_res.status_code == 200
        al_id = al_res.json()["alert"]["id"]

        import asyncio as _asyncio

        async def _trigger_tick() -> None:
            await app.state.engine._on_ws_price_tick("BTC/USDT", below_px * 0.999, -2.5, 1700000000.0)

        _asyncio.run(_trigger_tick())

        # Both Open Order -> Position promotion AND Price Alert triggered
        assert len(client.get("/api/orders").json()["orders"]) == 0
        pos_list = client.get("/api/positions").json()["positions"]
        assert len(pos_list) == 1
        assert pos_list[0]["order_type"] == "LIMIT_GTC"
        assert bool(pos_list[0]["maker_filled"]) is True
        assert cid2 == pos_list[0]["client_order_id"]

        alerts_now = client.get("/api/alerts").json()["alerts"]
        trig = next(a for a in alerts_now if a["id"] == al_id)
        assert int(trig["triggered"]) == 1
        assert client.delete(f"/api/alerts/{al_id}").status_code == 200


def test_fase3_execution_quality_analytics_and_chart_vwap_rsi14(tmp_path):
    from datetime import datetime, timezone
    from bot.analytics.evaluator import compute_trade_analytics, export_trades_csv

    cfg = BotConfig(data_dir=tmp_path / "f3_db", auth_enabled=False)
    app = create_app(config=cfg, offline_mode=True, auth_enabled=False)
    db = app.state.db
    now = datetime.now(timezone.utc).isoformat()
    db.insert_trade(
        symbol="BTC/USDT",
        side="LONG",
        qty=0.1,
        entry_price=50000.0,
        exit_price=50500.0,
        fee=2.0,
        slippage_cost=0.0,
        realized_pnl=48.0,
        realized_pnl_pct=9.6,
        reason="TAKE_PROFIT",
        opened_at=now,
        broker_mode="EXCHANGE_TESTNET",
        order_type="SMART_MAKER",
        maker_filled=True,
        expected_price=50010.0,
        spread_pct=0.0004,
    )
    db.insert_trade(
        symbol="ETH/USDT",
        side="SHORT",
        qty=1.0,
        entry_price=3000.0,
        exit_price=2980.0,
        fee=3.0,
        slippage_cost=1.5,
        realized_pnl=15.5,
        realized_pnl_pct=5.1,
        reason="TAKE_PROFIT",
        opened_at=now,
        broker_mode="PAPER_LOCAL",
        order_type="MARKET",
        maker_filled=False,
        expected_price=3003.0,
        spread_pct=0.0008,
    )

    ana = compute_trade_analytics(db)
    eq = ana["execution_quality"]
    assert eq["total_trades"] == 2
    assert eq["maker_count"] == 1
    assert eq["maker_fill_rate_pct"] == 50.0
    assert eq["total_fees_usd"] == pytest.approx(5.0, abs=1e-4)
    assert len(eq["by_order_type"]) == 2
    assert len(eq["by_broker_mode"]) == 2

    csv_text = export_trades_csv(db.get_trades())
    assert "order_type" in csv_text and "maker_filled" in csv_text

    with TestClient(app) as client:
        ov = client.get("/api/analytics/overview").json()
        assert ov["trade_analytics"]["execution_quality"]["maker_fill_rate_pct"] == 50.0

        mkt = client.get("/api/market?symbol=BTC/USDT&timeframe=15m&limit=120").json()
        assert len(mkt["vwap"]) > 10
        assert len(mkt["rsi14"]) > 10
        assert all(0.0 <= pt["value"] <= 100.0 for pt in mkt["rsi14"])








