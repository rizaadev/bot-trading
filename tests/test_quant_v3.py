"""Tests for AegisAI v3 Quant Lab: Partial TP1+Break-Even, Monte Carlo, Portfolio Backtest, Optimizer."""

from __future__ import annotations

import pandas as pd

from bot.data.market_data import generate_synthetic_ohlcv
from bot.engine.backtester import simulate_oos_backtest
from bot.engine.quant_lab import (
    run_monte_carlo_simulation,
    run_portfolio_backtest,
    run_walk_forward_optimizer,
)
from bot.ml.model import SignalModelManager
from bot.risk.risk_manager import RiskManager, RiskParams


def test_partial_tp1_scales_out_and_moves_sl_to_breakeven():
    # Unit-level RiskManager check
    rm = RiskManager(
        RiskParams(
            enable_partial_tp=True,
            partial_tp_ratio=0.50,
            atr_tp1_mult=1.5,
            move_sl_to_breakeven_on_tp1=True,
            fee_rate=0.001,
            slippage_rate=0.0005,
        )
    )
    pt = rm.evaluate_partial_tp1(
        entry_price=100.0,
        current_stop_loss=96.0,
        tp1_price=103.0,
        tp1_hit=False,
        qty=1.0,
        bar_high=103.5,
    )
    assert pt.triggered is True
    assert pt.close_qty == 0.5
    assert pt.remaining_qty == 0.5
    assert pt.raw_exit_price == 103.0
    assert pt.new_stop_loss > 100.0 and pt.new_stop_loss < 103.0

    # Backtester integration check: Bar 0 BUY -> Bar 1 open fill -> Bar 2 hits TP1 -> Bar 3 drops to entry (hits BE SL)
    n = 10
    ts = [1_700_000_000_000 + i * 3_600_000 for i in range(n)]
    opens = [100.0] * n
    highs = [101.0] * n
    lows = [99.0] * n
    closes = [100.0] * n

    # Bar 2 spikes to 104 (hits TP1 ~ 103) without hitting TP2 (~ 110)
    opens[2] = 100.5
    highs[2] = 104.0
    lows[2] = 100.0
    closes[2] = 103.0

    # Bar 3 drops to 99.8 -> triggers moved Break-Even SL (> 100.0) instead of original 96.0 SL
    opens[3] = 102.5
    highs[3] = 102.5
    lows[3] = 99.8
    closes[3] = 100.0

    df = pd.DataFrame(
        {
            "timestamp": ts,
            "open": opens,
            "high": highs,
            "low": lows,
            "close": closes,
            "volume": [100.0] * n,
            "atr_14": [2.0] * n,
        }
    )
    probs = pd.Series([0.50] * n, dtype=float)
    probs.iloc[0] = 0.85

    rep = simulate_oos_backtest(
        symbol="BTC/USDT",
        timeframe="1h",
        featured_df=df,
        oos_probabilities=probs,
        initial_capital=10000.0,
        buy_prob_threshold=0.60,
        sell_prob_threshold=0.40,
        risk_params=RiskParams(
            enable_partial_tp=True,
            partial_tp_ratio=0.50,
            atr_sl_mult=2.0,
            atr_tp1_mult=1.5,
            atr_tp_mult=5.0,
            move_sl_to_breakeven_on_tp1=True,
            trailing_stop_enabled=False,
        ),
    )
    assert rep.total_trades == 2
    assert rep.trades[0]["reason"] == "PARTIAL_TP1"
    assert rep.trades[0]["realized_pnl"] > 0
    assert rep.trades[1]["reason"] == "STOP_LOSS"
    assert rep.trades[1]["exit_price"] >= 100.0


def test_monte_carlo_simulation_metrics_and_bounds():
    assert run_monte_carlo_simulation([], initial_capital=10000.0)["available"] is False

    trades = [
        {"realized_pnl": 180.0},
        {"realized_pnl": -95.0},
        {"realized_pnl": 240.0},
        {"realized_pnl": -80.0},
        {"realized_pnl": 150.0},
        {"realized_pnl": 110.0},
        {"realized_pnl": -70.0},
        {"realized_pnl": 210.0},
    ]
    mc = run_monte_carlo_simulation(trades, initial_capital=10000.0, simulations=1000, seed=42)
    assert mc["available"] is True
    assert mc["simulations"] == 1000
    assert mc["trades_per_path"] == 8
    assert mc["p05_final_equity"] <= mc["median_final_equity"] <= mc["p95_final_equity"]
    assert 0.0 <= mc["prob_profit_pct"] <= 100.0
    assert 0.0 <= mc["prob_ruin_pct"] <= 100.0
    assert len(mc["percentile_fan"]) == 9


def test_multi_asset_portfolio_backtest_shared_capital(tmp_path):
    symbol_dfs = {
        "BTC/USDT": generate_synthetic_ohlcv(bars=360, start_price=60000.0, seed=11),
        "ETH/USDT": generate_synthetic_ohlcv(bars=360, start_price=3200.0, seed=22),
        "SOL/USDT": generate_synthetic_ohlcv(bars=360, start_price=150.0, seed=33),
    }
    mgr = SignalModelManager(
        models_dir=tmp_path,
        horizon_bars=4,
        target_return_pct=0.004,
        buy_prob_threshold=0.52,
        enable_ensemble_xgb=True,
        enable_regime_switching=True,
    )
    res = run_portfolio_backtest(
        model_manager=mgr,
        symbol_dfs=symbol_dfs,
        timeframe="1h",
        initial_capital=10000.0,
        risk_params=RiskParams(max_open_positions=2, enable_partial_tp=True),
        n_splits=4,
    )
    assert res["symbols"] == ["BTC/USDT", "ETH/USDT", "SOL/USDT"]
    assert res["oos_bars"] >= 100
    assert res["max_open_positions"] == 2
    assert len(res["per_asset"]) == 3
    assert set(res["correlation_matrix"].keys()) == {"BTC/USDT", "ETH/USDT", "SOL/USDT"}
    assert len(res["equity_curve"]) == res["oos_bars"]
    assert "monte_carlo" in res


def test_walk_forward_optimizer_nested_holdout(tmp_path):
    df = generate_synthetic_ohlcv(bars=380, start_price=62000.0, seed=55)
    mgr = SignalModelManager(
        models_dir=tmp_path,
        horizon_bars=4,
        target_return_pct=0.004,
        enable_ensemble_xgb=True,
        enable_regime_switching=True,
    )
    res = run_walk_forward_optimizer(
        model_manager=mgr,
        symbol="BTC/USDT",
        timeframe="1h",
        ohlcv_df=df,
        initial_capital=10000.0,
        n_splits=4,
    )
    assert res["combinations_tested"] == 36
    assert res["opt_bars"] >= 30
    assert res["holdout_bars"] >= 25
    assert "buy_prob_threshold" in res["best_params"]
    assert "return_pct" in res["holdout_metrics"]
    assert len(res["top_trials"]) == 10
    assert isinstance(res["generalization_warning"], bool)
