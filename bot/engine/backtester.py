"""Event-driven walk-forward backtester with next-bar execution, regime switching, and fees/slippage."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import numpy as np
import pandas as pd

from bot.ml.model import SignalModelManager
from bot.ml.regime import blend_signal_with_regime, summarize_regime_distribution
from bot.quant import (
    bayesian_fuse_probability,
    compute_side_win_prob,
    find_post_macro_event,
    generate_macro_events_for_range,
    get_crew_sl_tp_factors,
    select_crew_strategy,
)
from bot.risk.risk_manager import RiskManager, RiskParams

BARS_PER_YEAR: dict[str, float] = {
    "1s": 31_536_000.0,
    "1m": 525_600.0,
    "3m": 175_200.0,
    "5m": 105_120.0,
    "15m": 35_040.0,
    "30m": 17_520.0,
    "1h": 8_760.0,
    "2h": 4_380.0,
    "4h": 2_190.0,
    "6h": 1_460.0,
    "12h": 730.0,
    "1d": 365.0,
    "3d": 121.7,
    "1w": 52.0,
    "1M": 12.0,
}


@dataclass
class BacktestReport:
    symbol: str
    timeframe: str
    initial_capital: float
    final_equity: float
    total_return_pct: float
    buy_and_hold_return_pct: float
    sharpe_ratio: float
    sortino_ratio: float
    max_drawdown_pct: float
    win_rate_pct: float
    profit_factor: float
    total_trades: int
    avg_win_pct: float
    avg_loss_pct: float
    total_fees: float
    oos_bars: int
    regime_switching_enabled: bool = False
    regime_breakdown: dict[str, int] = field(default_factory=dict)
    strategy_crew_enabled: bool = False
    ev_gate_enabled: bool = False
    kelly_sizing_enabled: bool = False
    bayesian_fusion_enabled: bool = False
    ev_blocked_count: int = 0
    crew_paused_count: int = 0
    strategy_breakdown: list[dict[str, Any]] = field(default_factory=list)
    model_metrics: dict[str, Any] = field(default_factory=dict)
    top_features: list[dict[str, Any]] = field(default_factory=list)
    monte_carlo: dict[str, Any] = field(default_factory=dict)
    equity_curve: list[dict[str, Any]] = field(default_factory=list)
    trades: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "timeframe": self.timeframe,
            "initial_capital": round(self.initial_capital, 2),
            "final_equity": round(self.final_equity, 2),
            "total_return_pct": round(self.total_return_pct, 2),
            "buy_and_hold_return_pct": round(self.buy_and_hold_return_pct, 2),
            "sharpe_ratio": round(self.sharpe_ratio, 3),
            "sortino_ratio": round(self.sortino_ratio, 3),
            "max_drawdown_pct": round(self.max_drawdown_pct, 2),
            "win_rate_pct": round(self.win_rate_pct, 2),
            "profit_factor": round(self.profit_factor, 3),
            "total_trades": self.total_trades,
            "avg_win_pct": round(self.avg_win_pct, 2),
            "avg_loss_pct": round(self.avg_loss_pct, 2),
            "total_fees": round(self.total_fees, 2),
            "oos_bars": self.oos_bars,
            "regime_switching_enabled": self.regime_switching_enabled,
            "regime_breakdown": self.regime_breakdown,
            "strategy_crew_enabled": self.strategy_crew_enabled,
            "ev_gate_enabled": self.ev_gate_enabled,
            "kelly_sizing_enabled": self.kelly_sizing_enabled,
            "bayesian_fusion_enabled": self.bayesian_fusion_enabled,
            "ev_blocked_count": self.ev_blocked_count,
            "crew_paused_count": self.crew_paused_count,
            "strategy_breakdown": self.strategy_breakdown,
            "model_metrics": self.model_metrics,
            "top_features": self.top_features,
            "monte_carlo": self.monte_carlo,
            "equity_curve": self.equity_curve,
            "trades": self.trades,
        }


def _ms_to_iso(ts_ms: int) -> str:
    return datetime.fromtimestamp(ts_ms / 1000.0, tz=timezone.utc).replace(microsecond=0).isoformat()


def _ms_to_date(ts_ms: int) -> str:
    return datetime.fromtimestamp(ts_ms / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d")


def simulate_oos_backtest(
    symbol: str,
    timeframe: str,
    featured_df: pd.DataFrame,
    oos_probabilities: pd.Series,
    initial_capital: float = 10000.0,
    buy_prob_threshold: float = 0.56,
    sell_prob_threshold: float = 0.42,
    risk_params: RiskParams | None = None,
    model_metrics: dict[str, Any] | None = None,
    top_features: list[dict[str, Any]] | None = None,
    enable_regime_switching: bool = False,
    allow_short: bool = False,
    enable_ev_gate: bool = False,
    enable_kelly_sizing: bool = False,
    enable_strategy_crew: bool = False,
    enable_bayesian_fusion: bool = False,
    fx_rate: float = 1.0,
) -> BacktestReport:
    """Run an anti-lookahead bar-by-bar backtest over strictly out-of-sample probabilities."""
    from dataclasses import replace as _dc_replace

    fx = max(1e-9, float(fx_rate or 1.0))

    base_rp = risk_params or RiskParams()
    eff_rp = _dc_replace(
        base_rp,
        enable_ev_gate=bool(enable_ev_gate),
        enable_kelly_sizing=bool(enable_kelly_sizing),
    )
    risk = RiskManager(eff_rp)
    apply_ev_kelly = bool(enable_ev_gate or enable_kelly_sizing)
    valid_mask = oos_probabilities.notna()
    if valid_mask.sum() < 10:
        raise ValueError("Jumlah bar Out-Of-Sample terlalu sedikit untuk backtest.")

    start_pos = int(np.flatnonzero(valid_mask.to_numpy())[0])
    sim_df = featured_df.iloc[start_pos:].reset_index(drop=True)
    probs = oos_probabilities.iloc[start_pos:].reset_index(drop=True)

    cash = float(initial_capital)
    peak_equity = float(initial_capital)
    day_start_equity = float(initial_capital)
    current_day = _ms_to_date(int(sim_df.loc[0, "timestamp"]))
    first_close = float(sim_df.loc[0, "close"])

    position: dict[str, Any] | None = None
    pending_action: str | None = None
    pending_atr: float = 0.0
    pending_size_mult: float = 1.0
    pending_regime: str = "SIDEWAYS"
    pending_strategy_id: str = "TREND_RIDER"
    pending_sl_factor: float = 1.0
    pending_tp_factor: float = 1.0
    pending_tp1_factor: float = 1.0
    pending_trail_factor: float = 1.0
    pending_win_prob: float | None = None
    pending_funding_rate: float = 0.0
    ev_blocked_count: int = 0
    crew_paused_count: int = 0

    trades: list[dict[str, Any]] = []
    equity_curve: list[dict[str, Any]] = []
    total_fees = 0.0
    max_dd = 0.0

    def _record_full_close(pos: dict[str, Any], raw_px: float, reason: str, ts_ms: int) -> None:
        nonlocal cash, total_fees
        pos_side = pos.get("side", "LONG")
        exit_price, exit_fee, _ = risk.apply_exit_costs(raw_px, pos["qty"], side=pos_side, fx_rate=fx)
        total_fees += exit_fee
        margin_used = float(pos.get("margin_used") or (pos["qty"] * pos["entry_price"] * fx / max(1, pos.get("leverage", 1))))
        net_pnl, pnl_pct = risk.compute_pnl(
            side=pos_side,
            entry_price=pos["entry_price"],
            exit_price=exit_price,
            qty=pos["qty"],
            entry_fee=pos["entry_fee"],
            exit_fee=exit_fee,
            margin_used=margin_used,
            fx_rate=fx,
        )
        # Isolated-margin protection: loss cannot exceed posted margin_used (floor returned cash at 0)
        is_isolated_futures = risk.params.market_type == "futures" and max(1, int(pos.get("leverage", 1))) >= 1
        returned = margin_used + pos["entry_fee"] + net_pnl
        if is_isolated_futures and returned < 0.0:
            net_pnl = -(margin_used + pos["entry_fee"])
            pnl_pct = -100.0
            returned = 0.0
        cash = max(0.0, cash + returned)
        trades.append(
            {
                "symbol": symbol,
                "side": pos_side,
                "qty": round(pos["qty"], 6),
                "entry_price": round(pos["entry_price"], 4),
                "exit_price": round(exit_price, 4),
                "fee": round(pos["entry_fee"] + exit_fee, 4),
                "realized_pnl": round(net_pnl, 2),
                "realized_pnl_pct": round(pnl_pct, 2),
                "reason": reason,
                "regime": pos.get("regime", "SIDEWAYS"),
                "strategy_id": pos.get("strategy_id", "TREND_RIDER"),
                "opened_at": pos["opened_at"],
                "closed_at": _ms_to_iso(ts_ms),
                "entry_time": pos["entry_time"],
                "exit_time": ts_ms // 1000,
            }
        )

    n_bars = len(sim_df)
    macro_events = (
        generate_macro_events_for_range(
            datetime.fromtimestamp(int(sim_df["timestamp"].iloc[0]) / 1000.0, tz=timezone.utc),
            datetime.fromtimestamp(int(sim_df["timestamp"].iloc[-1]) / 1000.0, tz=timezone.utc),
        )
        if n_bars > 0
        else []
    )
    prev_ts_ms: int | None = None
    for i in range(n_bars):
        row = sim_df.iloc[i]
        ts_ms = int(row["timestamp"])
        bar_open = float(row["open"])
        bar_high = float(row["high"])
        bar_low = float(row["low"])
        bar_close = float(row["close"])
        bar_atr = (
            float(row["atr_14"]) if "atr_14" in row and pd.notna(row["atr_14"]) else bar_close * 0.015
        )

        bar_day = _ms_to_date(ts_ms)
        if bar_day != current_day:
            current_day = bar_day
            if position:
                m_used = float(position["margin_used"])
                u_open = (
                    (position["entry_price"] - bar_open) * position["qty"] * fx
                    if position["side"] == "SHORT"
                    else (bar_open - position["entry_price"]) * position["qty"] * fx
                )
                day_start_equity = cash + m_used + u_open
            else:
                day_start_equity = cash

        # 1. Execute pending signal at THIS bar's OPEN (strict anti-lookahead)
        if pending_action == "BUY" and position is None:
            plan = risk.plan_long_entry(
                symbol=symbol,
                market_price=bar_open,
                atr=pending_atr or bar_atr,
                cash=cash,
                equity=cash,
                peak_equity=peak_equity,
                day_start_equity=day_start_equity,
                open_positions_count=0,
                kill_switch=False,
                ai_size_multiplier=pending_size_mult,
                win_prob=pending_win_prob if apply_ev_kelly else None,
                funding_rate=pending_funding_rate,
                sl_mult_factor=pending_sl_factor,
                tp_mult_factor=pending_tp_factor,
                tp1_mult_factor=pending_tp1_factor,
                fx_rate=fx,
            )
            if not plan.approved and "EV Gate" in plan.reason:
                ev_blocked_count += 1
            if plan.approved:
                cash -= plan.margin_required + plan.fee
                total_fees += plan.fee
                position = {
                    "side": "LONG",
                    "leverage": plan.leverage,
                    "margin_used": plan.margin_required,
                    "liquidation_price": plan.liquidation_price,
                    "qty": plan.qty,
                    "entry_price": plan.entry_price,
                    "entry_fee": plan.fee,
                    "stop_loss": plan.stop_loss,
                    "tp1_price": plan.tp1_price,
                    "tp1_hit": False,
                    "take_profit": plan.take_profit,
                    "highest_price": bar_open,
                    "atr": pending_atr or bar_atr,
                    "opened_at": _ms_to_iso(ts_ms),
                    "entry_time": ts_ms // 1000,
                    "regime": pending_regime,
                    "strategy_id": pending_strategy_id,
                    "trailing_mult_factor": pending_trail_factor,
                }
        elif pending_action == "SHORT" and allow_short and position is None:
            plan = risk.plan_short_entry(
                symbol=symbol,
                market_price=bar_open,
                atr=pending_atr or bar_atr,
                cash=cash,
                equity=cash,
                peak_equity=peak_equity,
                day_start_equity=day_start_equity,
                open_positions_count=0,
                kill_switch=False,
                ai_size_multiplier=pending_size_mult,
                win_prob=pending_win_prob if apply_ev_kelly else None,
                funding_rate=pending_funding_rate,
                sl_mult_factor=pending_sl_factor,
                tp_mult_factor=pending_tp_factor,
                tp1_mult_factor=pending_tp1_factor,
                fx_rate=fx,
            )
            if not plan.approved and "EV Gate" in plan.reason:
                ev_blocked_count += 1
            if plan.approved:
                cash -= plan.margin_required + plan.fee
                total_fees += plan.fee
                position = {
                    "side": "SHORT",
                    "leverage": plan.leverage,
                    "margin_used": plan.margin_required,
                    "liquidation_price": plan.liquidation_price,
                    "qty": plan.qty,
                    "entry_price": plan.entry_price,
                    "entry_fee": plan.fee,
                    "stop_loss": plan.stop_loss,
                    "tp1_price": plan.tp1_price,
                    "tp1_hit": False,
                    "take_profit": plan.take_profit,
                    "highest_price": bar_open,  # stores lowest favorable price for SHORT
                    "atr": pending_atr or bar_atr,
                    "opened_at": _ms_to_iso(ts_ms),
                    "entry_time": ts_ms // 1000,
                    "regime": pending_regime,
                    "strategy_id": pending_strategy_id,
                    "trailing_mult_factor": pending_trail_factor,
                }
        elif pending_action == "SELL" and position is not None and position["side"] == "LONG":
            _record_full_close(position, bar_open, "ML_SELL_SIGNAL", ts_ms)
            position = None
        elif pending_action == "BUY_COVER" and position is not None and position["side"] == "SHORT":
            _record_full_close(position, bar_open, "ML_BUY_EXIT", ts_ms)
            position = None

        pending_action = None
        pending_atr = 0.0
        pending_size_mult = 1.0
        pending_sl_factor = 1.0
        pending_tp_factor = 1.0
        pending_tp1_factor = 1.0
        pending_trail_factor = 1.0
        pending_win_prob = None
        pending_funding_rate = 0.0

        # 2. Intra-bar conservative Liquidation -> SL -> Partial TP1 -> TP2 check & trailing stop update
        if position is not None:
            pos_side = position["side"]
            liq_px = float(position.get("liquidation_price") or 0.0)
            hit_liq = (
                liq_px > 0.0
                and risk.params.market_type == "futures"
                and ((bar_high >= liq_px) if pos_side == "SHORT" else (bar_low <= liq_px))
            )
            hit_sl = (bar_high >= position["stop_loss"]) if pos_side == "SHORT" else (bar_low <= position["stop_loss"])
            if hit_liq:
                _record_full_close(position, liq_px, "LIQUIDATION", ts_ms)
                position = None
            elif hit_sl:
                if pos_side == "SHORT":
                    raw_exit = max(bar_open, position["stop_loss"]) if bar_open > position["stop_loss"] else position["stop_loss"]
                else:
                    raw_exit = min(bar_open, position["stop_loss"]) if bar_open < position["stop_loss"] else position["stop_loss"]
                _record_full_close(position, raw_exit, "STOP_LOSS", ts_ms)
                position = None
            else:
                tp1_triggered_now = False
                if not position["tp1_hit"]:
                    pt = risk.evaluate_partial_tp1(
                        entry_price=position["entry_price"],
                        current_stop_loss=position["stop_loss"],
                        tp1_price=position["tp1_price"],
                        tp1_hit=position["tp1_hit"],
                        qty=position["qty"],
                        bar_high=bar_high,
                        side=pos_side,
                        bar_low=bar_low,
                        fx_rate=fx,
                    )
                    if pt.triggered:
                        tp1_triggered_now = True
                        frac = pt.close_qty / max(position["qty"], 1e-12)
                        part_entry_fee = position["entry_fee"] * frac
                        part_margin = position["margin_used"] * frac
                        exit_price, exit_fee, _ = risk.apply_exit_costs(pt.raw_exit_price, pt.close_qty, side=pos_side, fx_rate=fx)
                        total_fees += exit_fee
                        net_pnl, pnl_pct = risk.compute_pnl(
                            side=pos_side,
                            entry_price=position["entry_price"],
                            exit_price=exit_price,
                            qty=pt.close_qty,
                            entry_fee=part_entry_fee,
                            exit_fee=exit_fee,
                            margin_used=part_margin,
                            fx_rate=fx,
                        )
                        cash += part_margin + part_entry_fee + net_pnl
                        trades.append(
                            {
                                "symbol": symbol,
                                "side": pos_side,
                                "qty": round(pt.close_qty, 6),
                                "entry_price": round(position["entry_price"], 4),
                                "exit_price": round(exit_price, 4),
                                "fee": round(part_entry_fee + exit_fee, 4),
                                "realized_pnl": round(net_pnl, 2),
                                "realized_pnl_pct": round(pnl_pct, 2),
                                "reason": "PARTIAL_TP1",
                                "regime": position.get("regime", "SIDEWAYS"),
                                "strategy_id": position.get("strategy_id", "TREND_RIDER"),
                                "opened_at": position["opened_at"],
                                "closed_at": _ms_to_iso(ts_ms),
                                "entry_time": position["entry_time"],
                                "exit_time": ts_ms // 1000,
                            }
                        )
                        position["qty"] = pt.remaining_qty
                        position["entry_fee"] -= part_entry_fee
                        position["margin_used"] -= part_margin
                        position["tp1_hit"] = True
                        position["stop_loss"] = pt.new_stop_loss

                hit_tp2 = (bar_low <= position["take_profit"]) if pos_side == "SHORT" else (bar_high >= position["take_profit"])
                if hit_tp2:
                    if pos_side == "SHORT":
                        raw_exit = min(bar_open, position["take_profit"]) if bar_open < position["take_profit"] else position["take_profit"]
                    else:
                        raw_exit = max(bar_open, position["take_profit"]) if bar_open > position["take_profit"] else position["take_profit"]
                    _record_full_close(position, raw_exit, "TAKE_PROFIT", ts_ms)
                    position = None
                elif tp1_triggered_now and (
                    (pos_side == "SHORT" and bar_close >= position["stop_loss"])
                    or (pos_side != "SHORT" and bar_close <= position["stop_loss"])
                ):
                    _record_full_close(position, position["stop_loss"], "STOP_LOSS_BE", ts_ms)
                    position = None
                else:
                    new_sl, new_ext = risk.update_trailing_stop(
                        entry_price=position["entry_price"],
                        current_stop_loss=position["stop_loss"],
                        highest_price=position["highest_price"],
                        current_high=bar_high,
                        atr=bar_atr,
                        side=pos_side,
                        current_low=bar_low,
                        trailing_mult_factor=float(position.get("trailing_mult_factor", 1.0)),
                    )
                    position["stop_loss"] = new_sl
                    position["highest_price"] = new_ext

        # 8h UTC boundary-exact funding rate cashflow for Futures simulation (safe against NaN & multi-bar granularity)
        if position is not None and (risk.params.market_type == "futures" or allow_short) and "funding_rate" in row and prev_ts_ms is not None:
            crossed_slots = (ts_ms // 28_800_000) - (prev_ts_ms // 28_800_000)
            if crossed_slots > 0:
                fr_raw = row["funding_rate"]
                fr = float(fr_raw) if pd.notna(fr_raw) and np.isfinite(float(fr_raw)) else 0.0
                if fr != 0.0:
                    notional_mtm = position["qty"] * bar_close * fx
                    delta_cash = ((-notional_mtm * fr) if position["side"] == "LONG" else (notional_mtm * fr)) * crossed_slots
                    cash = max(0.0, cash + delta_cash)
        prev_ts_ms = ts_ms

        # 3. Close any leftover open position on final bar
        if i == n_bars - 1 and position is not None:
            _record_full_close(position, bar_close, "END_OF_BACKTEST", ts_ms)
            position = None

        # 4. Mark-to-market equity & drawdown
        if position is not None:
            u_pnl = (
                (position["entry_price"] - bar_close) * position["qty"] * fx
                if position["side"] == "SHORT"
                else (bar_close - position["entry_price"]) * position["qty"] * fx
            )
            equity = cash + position["margin_used"] + u_pnl
        else:
            equity = cash
        peak_equity = max(peak_equity, equity)
        dd_pct = ((peak_equity - equity) / peak_equity * 100.0) if peak_equity > 0 else 0.0
        max_dd = max(max_dd, dd_pct)
        benchmark = initial_capital * (bar_close / first_close) if first_close > 0 else initial_capital

        equity_curve.append(
            {
                "time": ts_ms // 1000,
                "timestamp": _ms_to_iso(ts_ms),
                "equity": round(equity, 2),
                "benchmark": round(benchmark, 2),
                "drawdown_pct": round(dd_pct, 2),
            }
        )

        # 5. Evaluate signal at bar i close for execution at bar i+1 open
        p_up = probs.iloc[i]
        if i < n_bars - 1 and pd.notna(p_up):
            row_dict = row.to_dict()
            bar_deriv = {
                "funding_rate": float(row_dict["funding_rate"])
                if "funding_rate" in row_dict and pd.notna(row_dict["funding_rate"])
                else 0.0,
                "oi_change_24h": float(row_dict["oi_change_24h"])
                if "oi_change_24h" in row_dict and pd.notna(row_dict["oi_change_24h"])
                else 0.0,
                "fear_greed_index": float(row_dict["fear_greed"])
                if "fear_greed" in row_dict and pd.notna(row_dict["fear_greed"])
                else 50.0,
            }
            if enable_regime_switching:
                reg = blend_signal_with_regime(
                    ml_prob=float(p_up),
                    row=row_dict,
                    base_buy_threshold=buy_prob_threshold,
                    base_sell_threshold=sell_prob_threshold,
                    enable_regime_switching=True,
                )
                eff_prob = reg.blended_prob
                eff_buy_t = reg.effective_buy_threshold
                eff_sell_t = reg.effective_sell_threshold
                size_mult = reg.regime_size_factor
                reg_label = reg.regime
            else:
                eff_prob = float(p_up)
                eff_buy_t = buy_prob_threshold
                eff_sell_t = sell_prob_threshold
                size_mult = 1.0
                reg_label = "ENSEMBLE_ONLY"

            if enable_bayesian_fusion:
                b_res = bayesian_fuse_probability(
                    prior_prob=eff_prob,
                    derivatives=bar_deriv,
                    enabled=True,
                )
                eff_prob = b_res.posterior_prob

            sig = "BUY" if eff_prob >= eff_buy_t else ("SELL" if eff_prob <= eff_sell_t else "HOLD")

            if position is None and (sig == "BUY" or (sig == "SELL" and allow_short)):
                bar_dt = datetime.fromtimestamp(ts_ms / 1000.0, tz=timezone.utc)
                post_macro = (
                    find_post_macro_event(symbol, bar_dt, events=macro_events)
                    if macro_events
                    else None
                )
                crew_sel = select_crew_strategy(
                    regime=reg_label,
                    signal=sig,
                    derivatives=bar_deriv,
                    all_trades=list(reversed(trades)),
                    enabled=enable_strategy_crew,
                    technicals=row_dict,
                    macro_post_event=post_macro,
                )
                if enable_strategy_crew and not crew_sel.allowed:
                    crew_paused_count += 1
                else:
                    eff_size = size_mult * (crew_sel.size_multiplier if enable_strategy_crew else 1.0)
                    pending_action = "BUY" if sig == "BUY" else "SHORT"
                    pending_atr = bar_atr
                    pending_size_mult = eff_size
                    pending_regime = reg_label
                    pending_strategy_id = crew_sel.strategy_id
                    pending_sl_factor = crew_sel.sl_mult_factor if enable_strategy_crew else 1.0
                    pending_tp_factor = crew_sel.tp_mult_factor if enable_strategy_crew else 1.0
                    pending_tp1_factor = crew_sel.tp1_mult_factor if enable_strategy_crew else 1.0
                    pending_trail_factor = crew_sel.trailing_mult_factor if enable_strategy_crew else 1.0
                    pending_win_prob = compute_side_win_prob(
                        eff_prob,
                        side="LONG" if sig == "BUY" else "SHORT",
                        model_metrics=model_metrics,
                    )
                    pending_funding_rate = bar_deriv["funding_rate"]
            elif position is not None and position["side"] == "LONG" and sig == "SELL":
                pending_action = "SELL"
            elif position is not None and position["side"] == "SHORT" and sig == "BUY":
                pending_action = "BUY_COVER"

    # Quantitative performance summary
    final_equity = equity_curve[-1]["equity"] if equity_curve else initial_capital
    total_return_pct = (final_equity / initial_capital - 1.0) * 100.0
    final_close = float(sim_df.iloc[-1]["close"])
    bh_return_pct = (final_close / first_close - 1.0) * 100.0 if first_close > 0 else 0.0

    eq_arr = np.array([pt["equity"] for pt in equity_curve], dtype=float)
    bar_returns = np.diff(eq_arr) / np.maximum(eq_arr[:-1], 1e-9) if len(eq_arr) > 2 else np.array([])
    ann_factor = BARS_PER_YEAR.get(timeframe, 8_760.0)

    sharpe = 0.0
    sortino = 0.0
    if len(bar_returns) > 2:
        std = float(np.std(bar_returns, ddof=1))
        if std > 1e-12:
            sharpe = float(np.mean(bar_returns) / std * np.sqrt(ann_factor))
        downside_diff = np.minimum(bar_returns, 0.0)
        d_std = float(np.sqrt(np.mean(downside_diff ** 2)))
        if d_std > 1e-12:
            sortino = float(np.mean(bar_returns) / d_std * np.sqrt(ann_factor))

    wins = [t for t in trades if t["realized_pnl"] > 0]
    losses = [t for t in trades if t["realized_pnl"] <= 0]
    win_rate_pct = (len(wins) / len(trades) * 100.0) if trades else 0.0
    gross_profit = sum(t["realized_pnl"] for t in wins)
    gross_loss = abs(sum(t["realized_pnl"] for t in losses))
    profit_factor = (gross_profit / gross_loss) if gross_loss > 0 else (99.99 if gross_profit > 0 else 0.0)
    avg_win_pct = float(np.mean([t["realized_pnl_pct"] for t in wins])) if wins else 0.0
    avg_loss_pct = float(np.mean([t["realized_pnl_pct"] for t in losses])) if losses else 0.0
    regime_dist = summarize_regime_distribution(sim_df) if "adx_14_raw" in sim_df.columns else {}
    strat_buckets: dict[str, list[dict[str, Any]]] = {}
    for t in trades:
        sid = str(t.get("strategy_id") or "TREND_RIDER")
        strat_buckets.setdefault(sid, []).append(t)
    strategy_breakdown = [
        {
            "strategy_id": sid,
            "trades": len(items),
            "wins": sum(1 for x in items if x["realized_pnl"] > 0),
            "win_rate_pct": round(sum(1 for x in items if x["realized_pnl"] > 0) / len(items) * 100.0, 2),
            "total_pnl": round(sum(x["realized_pnl"] for x in items), 2),
        }
        for sid, items in sorted(strat_buckets.items(), key=lambda kv: sum(x["realized_pnl"] for x in kv[1]), reverse=True)
    ]
    from bot.engine.quant_lab import run_monte_carlo_simulation

    monte_carlo = run_monte_carlo_simulation(trades, initial_capital=initial_capital)

    return BacktestReport(
        symbol=symbol.upper(),
        timeframe=timeframe,
        initial_capital=initial_capital,
        final_equity=final_equity,
        total_return_pct=total_return_pct,
        buy_and_hold_return_pct=bh_return_pct,
        sharpe_ratio=sharpe,
        sortino_ratio=sortino,
        max_drawdown_pct=max_dd,
        win_rate_pct=win_rate_pct,
        profit_factor=profit_factor,
        total_trades=len(trades),
        avg_win_pct=avg_win_pct,
        avg_loss_pct=avg_loss_pct,
        total_fees=total_fees,
        oos_bars=n_bars,
        regime_switching_enabled=enable_regime_switching,
        regime_breakdown=regime_dist,
        strategy_crew_enabled=enable_strategy_crew,
        ev_gate_enabled=enable_ev_gate,
        kelly_sizing_enabled=enable_kelly_sizing,
        bayesian_fusion_enabled=enable_bayesian_fusion,
        ev_blocked_count=ev_blocked_count,
        crew_paused_count=crew_paused_count,
        strategy_breakdown=strategy_breakdown,
        model_metrics=model_metrics or {},
        top_features=top_features or [],
        monte_carlo=monte_carlo,
        equity_curve=equity_curve,
        trades=trades,
    )


def run_walk_forward_backtest(
    model_manager: SignalModelManager,
    symbol: str,
    timeframe: str,
    ohlcv_df: pd.DataFrame,
    initial_capital: float = 10000.0,
    buy_prob_threshold: float | None = None,
    sell_prob_threshold: float | None = None,
    risk_params: RiskParams | None = None,
    n_splits: int = 5,
    save_model: bool = False,
    enable_regime_switching: bool | None = None,
    allow_short: bool = False,
    enable_ev_gate: bool = False,
    enable_kelly_sizing: bool = False,
    enable_strategy_crew: bool = False,
    enable_bayesian_fusion: bool = False,
    fx_rate: float = 1.0,
) -> BacktestReport:
    """Train walk-forward LightGBM+XGBoost ensemble and backtest on strict OOS predictions."""
    wf = model_manager.train_walk_forward(
        symbol=symbol,
        timeframe=timeframe,
        ohlcv_df=ohlcv_df,
        n_splits=n_splits,
        save=save_model,
    )
    use_regime = (
        model_manager.enable_regime_switching
        if enable_regime_switching is None
        else bool(enable_regime_switching)
    )
    return simulate_oos_backtest(
        symbol=symbol,
        timeframe=timeframe,
        featured_df=wf.featured_df,
        oos_probabilities=wf.oos_probabilities,
        initial_capital=initial_capital,
        buy_prob_threshold=(
            buy_prob_threshold if buy_prob_threshold is not None else model_manager.buy_prob_threshold
        ),
        sell_prob_threshold=(
            sell_prob_threshold if sell_prob_threshold is not None else model_manager.sell_prob_threshold
        ),
        risk_params=risk_params,
        model_metrics=wf.metrics,
        top_features=wf.top_features,
        enable_regime_switching=use_regime,
        allow_short=allow_short,
        enable_ev_gate=enable_ev_gate,
        enable_kelly_sizing=enable_kelly_sizing,
        enable_strategy_crew=enable_strategy_crew,
        enable_bayesian_fusion=enable_bayesian_fusion,
        fx_rate=fx_rate,
    )
