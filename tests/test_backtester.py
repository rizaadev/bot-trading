"""Tests for anti-lookahead event-driven backtester."""

from __future__ import annotations

import numpy as np
import pandas as pd

from bot.data.market_data import generate_synthetic_ohlcv
from bot.engine.backtester import run_walk_forward_backtest, simulate_oos_backtest
from bot.ml.model import SignalModelManager
from bot.risk.risk_manager import RiskParams


def test_backtester_executes_on_next_bar_open_and_prioritizes_sl():
    """Signal on bar 0 must fill at bar 1 open (not bar 0 close) and prioritize SL over TP."""
    n = 15
    ts = [1_700_000_000_000 + i * 3_600_000 for i in range(n)]
    opens = [100.0] * n
    highs = [101.0] * n
    lows = [99.0] * n
    closes = [100.0] * n

    # Bar 1 opens at 105 (gap up after signal at bar 0)
    opens[1] = 105.0
    highs[1] = 106.0
    lows[1] = 104.5
    closes[1] = 105.5

    # Bar 2 hits BOTH stop-loss (low=80) and take-profit (high=140)
    opens[2] = 105.5
    lows[2] = 80.0
    highs[2] = 140.0
    closes[2] = 120.0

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
    probs.iloc[0] = 0.80  # BUY signal at bar 0 close -> fills at bar 1 open (105.0)

    report = simulate_oos_backtest(
        symbol="BTC/USDT",
        timeframe="1h",
        featured_df=df,
        oos_probabilities=probs,
        initial_capital=10000.0,
        buy_prob_threshold=0.60,
        sell_prob_threshold=0.40,
        risk_params=RiskParams(fee_rate=0.001, slippage_rate=0.001, atr_sl_mult=2.0, atr_tp_mult=3.0),
    )

    assert report.total_trades == 1
    trade = report.trades[0]
    # Entry must reflect bar 1 open (105.0 * 1.001 = 105.105), NOT bar 0 close (100.0)
    assert abs(trade["entry_price"] - 105.105) < 0.01
    # Conservative intra-bar priority: SL beats TP when both hit on bar 2
    assert trade["reason"] == "STOP_LOSS"
    assert trade["realized_pnl"] < 0
    assert report.total_fees > 0


def test_walk_forward_backtest_end_to_end(tmp_path):
    df = generate_synthetic_ohlcv(bars=450, start_price=50000.0, seed=99)
    mgr = SignalModelManager(models_dir=tmp_path, horizon_bars=4, target_return_pct=0.004, buy_prob_threshold=0.52)

    report = run_walk_forward_backtest(
        model_manager=mgr,
        symbol="ETH/USDT",
        timeframe="1h",
        ohlcv_df=df,
        initial_capital=10000.0,
        n_splits=4,
        save_model=True,
    )
    data = report.to_dict()
    assert data["symbol"] == "ETH/USDT"
    assert data["oos_bars"] > 100
    assert len(data["equity_curve"]) == data["oos_bars"]
    assert data["final_equity"] > 0
    assert "oos_roc_auc" in data["model_metrics"]
