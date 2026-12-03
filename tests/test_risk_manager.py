"""Tests for deterministic RiskManager guardrails."""

from __future__ import annotations

from bot.risk.risk_manager import RiskManager, RiskParams


def test_atr_position_sizing_and_caps():
    rm = RiskManager(
        RiskParams(
            risk_per_trade_pct=0.015,
            max_position_pct=0.25,
            max_open_positions=3,
            atr_sl_mult=2.0,
            atr_tp_mult=3.0,
            fee_rate=0.001,
            slippage_rate=0.0005,
        )
    )
    plan = rm.plan_long_entry(
        symbol="BTC/USDT",
        market_price=50000.0,
        atr=1000.0,
        cash=10000.0,
        equity=10000.0,
        peak_equity=10000.0,
        day_start_equity=10000.0,
        open_positions_count=0,
        kill_switch=False,
        ai_size_multiplier=1.0,
    )
    assert plan.approved is True
    assert plan.entry_price > 50000.0  # includes slippage
    assert plan.stop_loss < plan.entry_price < plan.take_profit
    # Never exceeds max_position_pct of equity
    assert plan.notional <= 10000.0 * 0.25 + 1e-6
    assert plan.risk_amount <= 10000.0 * 0.015 + 1e-6

    # Reduced AI multiplier scales position down
    plan_half = rm.plan_long_entry(
        symbol="BTC/USDT",
        market_price=50000.0,
        atr=1000.0,
        cash=10000.0,
        equity=10000.0,
        peak_equity=10000.0,
        day_start_equity=10000.0,
        open_positions_count=0,
        ai_size_multiplier=0.5,
    )
    assert plan_half.approved is True
    assert plan_half.notional < plan.notional


def test_kill_switch_and_circuit_breakers_block_entries():
    rm = RiskManager(RiskParams(max_daily_loss_pct=0.05, max_total_drawdown_pct=0.15))

    # Kill-switch blocks immediately
    p1 = rm.plan_long_entry(
        "BTC/USDT", 50000.0, 500.0, 10000.0, 10000.0, 10000.0, 10000.0, 0, kill_switch=True
    )
    assert p1.approved is False
    assert "Kill-Switch" in p1.reason

    # Daily loss >= 5% blocks
    p2 = rm.plan_long_entry(
        "BTC/USDT", 50000.0, 500.0, 9400.0, 9400.0, 10000.0, 10000.0, 0, kill_switch=False
    )
    assert p2.approved is False
    assert "harian" in p2.reason

    # Total drawdown >= 15% blocks
    p3 = rm.plan_long_entry(
        "BTC/USDT", 50000.0, 500.0, 8400.0, 8400.0, 10000.0, 8500.0, 0, kill_switch=False
    )
    assert p3.approved is False
    assert "drawdown" in p3.reason


def test_trailing_stop_never_lowers_and_sl_beats_tp():
    rm = RiskManager(RiskParams(trailing_stop_enabled=True, trailing_stop_atr_mult=2.0))
    sl, hi = rm.update_trailing_stop(
        entry_price=100.0, current_stop_loss=96.0, highest_price=100.0, current_high=106.0, atr=2.0
    )
    assert hi == 106.0
    assert sl == 102.0  # 106 - 2*2

    # Price drops -> stop loss must NEVER decrease
    sl2, hi2 = rm.update_trailing_stop(
        entry_price=100.0, current_stop_loss=sl, highest_price=hi, current_high=101.0, atr=2.0
    )
    assert sl2 == sl and hi2 == hi

    # Both SL and TP touched in same bar -> conservative SL exit wins
    ex = rm.evaluate_bar_exit(stop_loss=95.0, take_profit=110.0, bar_low=94.0, bar_high=112.0, bar_close=108.0)
    assert ex.should_exit is True
    assert ex.reason == "STOP_LOSS"
