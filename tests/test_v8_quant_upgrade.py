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
    assert len(overview) == 4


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
        assert "strategy_crew" in qt and len(qt["strategy_crew"]) == 4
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
