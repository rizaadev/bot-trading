"""Deterministic risk engine: Spot & Perpetual Futures (Long/Short), Partial TP1 + BE, trailing & circuit breakers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from bot.quant.ev_kelly import evaluate_ev_and_kelly


@dataclass
class RiskParams:
    risk_per_trade_pct: float = 0.015
    max_position_pct: float = 0.25
    max_open_positions: int = 3
    atr_sl_mult: float = 2.0
    atr_tp_mult: float = 3.0
    enable_partial_tp: bool = False
    partial_tp_ratio: float = 0.50
    atr_tp1_mult: float = 1.5
    move_sl_to_breakeven_on_tp1: bool = True
    trailing_stop_enabled: bool = True
    trailing_stop_atr_mult: float = 2.0
    max_daily_loss_pct: float = 0.05
    max_total_drawdown_pct: float = 0.15
    fee_rate: float = 0.001
    slippage_rate: float = 0.0005
    min_order_notional: float = 10.0
    market_type: str = "spot"  # "spot" | "futures"
    enable_short_selling: bool = False
    leverage: int = 1
    enable_correlation_guard: bool = True
    max_pair_correlation: float = 0.85
    max_portfolio_heat_pct: float = 0.06
    enable_ev_gate: bool = True
    min_ev_edge_pct: float = 0.0005
    enable_kelly_sizing: bool = False
    kelly_fraction: float = 0.25


@dataclass
class CorrelationGuardResult:
    allowed: bool
    size_multiplier: float
    max_correlation: float
    correlated_with: str
    portfolio_heat_pct: float
    reason: str


@dataclass
class PositionOrderPlan:
    approved: bool
    reason: str
    symbol: str
    qty: float = 0.0
    entry_price: float = 0.0
    notional: float = 0.0
    fee: float = 0.0
    slippage_cost: float = 0.0
    stop_loss: float = 0.0
    tp1_price: float = 0.0
    take_profit: float = 0.0
    risk_amount: float = 0.0
    side: str = "LONG"
    leverage: int = 1
    margin_required: float = 0.0
    liquidation_price: float = 0.0
    ev_net_pct: float = 0.0
    kelly_multiplier: float = 1.0


@dataclass
class ExitCheck:
    should_exit: bool
    reason: str = ""
    raw_exit_price: float = 0.0


@dataclass
class PartialTPCheck:
    triggered: bool
    close_qty: float = 0.0
    remaining_qty: float = 0.0
    raw_exit_price: float = 0.0
    new_stop_loss: float = 0.0


class RiskManager:
    """Enforces hard risk limits that cannot be overridden by ML or LLM outputs."""

    def __init__(self, params: RiskParams | None = None) -> None:
        self.params = params or RiskParams()

    def check_circuit_breakers(
        self,
        equity: float,
        peak_equity: float,
        day_start_equity: float,
        kill_switch: bool,
    ) -> tuple[bool, str]:
        """Return (allowed, reason). False halts all new entries."""
        if kill_switch:
            return False, "Emergency Kill-Switch aktif — seluruh entry baru dihentikan."

        if equity <= 0:
            return False, "Ekuitas portofolio habis."

        if day_start_equity > 0:
            daily_loss = (day_start_equity - equity) / day_start_equity
            if daily_loss >= self.params.max_daily_loss_pct:
                return (
                    False,
                    f"Batas kerugian harian tercapai ({daily_loss:.2%} >= {self.params.max_daily_loss_pct:.2%}).",
                )

        if peak_equity > 0:
            total_dd = (peak_equity - equity) / peak_equity
            if total_dd >= self.params.max_total_drawdown_pct:
                return (
                    False,
                    f"Batas maksimum drawdown tercapai ({total_dd:.2%} >= {self.params.max_total_drawdown_pct:.2%}).",
                )

        return True, "OK"

    def _effective_leverage(self) -> int:
        if self.params.market_type == "futures":
            return max(1, min(5, int(self.params.leverage or 1)))
        return 1

    def plan_long_entry(
        self,
        symbol: str,
        market_price: float,
        atr: float,
        cash: float,
        equity: float,
        peak_equity: float,
        day_start_equity: float,
        open_positions_count: int,
        kill_switch: bool = False,
        ai_size_multiplier: float = 1.0,
        win_prob: float | None = None,
        funding_rate: float = 0.0,
        sl_mult_factor: float = 1.0,
        tp_mult_factor: float = 1.0,
        tp1_mult_factor: float = 1.0,
        fx_rate: float = 1.0,
    ) -> PositionOrderPlan:
        """Compute ATR-sized LONG entry plan under strict risk & margin limits."""
        allowed, breaker_reason = self.check_circuit_breakers(
            equity=equity,
            peak_equity=peak_equity,
            day_start_equity=day_start_equity,
            kill_switch=kill_switch,
        )
        if not allowed:
            return PositionOrderPlan(approved=False, reason=breaker_reason, symbol=symbol, side="LONG")

        if open_positions_count >= self.params.max_open_positions:
            return PositionOrderPlan(
                approved=False,
                reason=f"Batas maksimum posisi terbuka ({self.params.max_open_positions}) sudah tercapai.",
                symbol=symbol,
                side="LONG",
            )

        mult = float(min(1.0, max(0.0, ai_size_multiplier)))
        if mult <= 0.0:
            return PositionOrderPlan(
                approved=False,
                reason="Entry ditolak oleh validator AI (size_multiplier = 0).",
                symbol=symbol,
                side="LONG",
            )

        if market_price <= 0.0:
            return PositionOrderPlan(approved=False, reason="Harga pasar tidak valid.", symbol=symbol, side="LONG")

        lev = self._effective_leverage()
        effective_entry = market_price * (1.0 + self.params.slippage_rate)
        safe_atr = max(float(atr) if atr and atr > 0 else 0.0, effective_entry * 0.004)
        sl_f = max(0.5, min(2.0, float(sl_mult_factor or 1.0)))
        tp_f = max(0.5, min(2.0, float(tp_mult_factor or 1.0)))
        tp1_f = max(0.5, min(2.0, float(tp1_mult_factor or 1.0)))
        stop_distance = max(safe_atr * self.params.atr_sl_mult * sl_f, effective_entry * 0.008)
        tp_distance = max(safe_atr * self.params.atr_tp_mult * tp_f, stop_distance * 1.2)
        tp1_distance = min(
            max(safe_atr * self.params.atr_tp1_mult * tp1_f, stop_distance * 0.65),
            tp_distance * 0.75,
        )

        stop_loss = max(effective_entry - stop_distance, effective_entry * 0.5)
        tp1_price = effective_entry + tp1_distance
        take_profit = effective_entry + tp_distance
        liq_price = effective_entry * max(0.05, 1.0 - 0.90 / lev) if self.params.market_type == "futures" else 0.0

        ev_net_pct = 0.0
        kelly_mult = 1.0
        if win_prob is not None:
            ev_res = evaluate_ev_and_kelly(
                win_prob=float(win_prob),
                entry_price=effective_entry,
                stop_loss=stop_loss,
                take_profit=take_profit,
                side="LONG",
                fee_rate=self.params.fee_rate,
                slippage_rate=self.params.slippage_rate,
                min_ev_edge_pct=self.params.min_ev_edge_pct,
                enable_ev_gate=self.params.enable_ev_gate,
                enable_kelly_sizing=self.params.enable_kelly_sizing,
                kelly_fraction=self.params.kelly_fraction,
                base_risk_per_trade_pct=self.params.risk_per_trade_pct,
                funding_rate=funding_rate,
                is_futures=(self.params.market_type == "futures"),
            )
            ev_net_pct = ev_res.expected_value_pct
            kelly_mult = ev_res.kelly_size_multiplier
            if not ev_res.approved:
                return PositionOrderPlan(
                    approved=False,
                    reason=ev_res.reason,
                    symbol=symbol,
                    side="LONG",
                    ev_net_pct=ev_net_pct,
                    kelly_multiplier=kelly_mult,
                )

        fx = max(1e-9, float(fx_rate or 1.0))
        risk_budget = equity * self.params.risk_per_trade_pct * mult * kelly_mult
        qty_by_risk = risk_budget / (stop_distance * fx)

        max_notional_cap = equity * self.params.max_position_pct * min(1.0, mult) * lev
        max_cash_notional = (cash * lev) / (1.0 + self.params.fee_rate * lev)
        allowed_notional = min(qty_by_risk * effective_entry * fx, max_notional_cap, max_cash_notional)

        if allowed_notional < self.params.min_order_notional:
            return PositionOrderPlan(
                approved=False,
                reason=f"Ukuran order (${allowed_notional:.2f}) di bawah batas minimum (${self.params.min_order_notional:.2f}).",
                symbol=symbol,
                side="LONG",
                ev_net_pct=ev_net_pct,
                kelly_multiplier=kelly_mult,
            )

        qty = allowed_notional / (effective_entry * fx)
        notional = qty * effective_entry * fx
        margin_required = notional / lev
        fee = notional * self.params.fee_rate
        slippage_cost = qty * (effective_entry - market_price) * fx
        actual_risk = qty * (effective_entry - stop_loss) * fx

        return PositionOrderPlan(
            approved=True,
            reason="APPROVED",
            symbol=symbol,
            qty=qty,
            entry_price=effective_entry,
            notional=notional,
            fee=fee,
            slippage_cost=slippage_cost,
            stop_loss=stop_loss,
            tp1_price=tp1_price,
            take_profit=take_profit,
            risk_amount=actual_risk,
            side="LONG",
            leverage=lev,
            margin_required=margin_required,
            liquidation_price=liq_price,
            ev_net_pct=ev_net_pct,
            kelly_multiplier=kelly_mult,
        )

    def plan_short_entry(
        self,
        symbol: str,
        market_price: float,
        atr: float,
        cash: float,
        equity: float,
        peak_equity: float,
        day_start_equity: float,
        open_positions_count: int,
        kill_switch: bool = False,
        ai_size_multiplier: float = 1.0,
        win_prob: float | None = None,
        funding_rate: float = 0.0,
        sl_mult_factor: float = 1.0,
        tp_mult_factor: float = 1.0,
        tp1_mult_factor: float = 1.0,
        fx_rate: float = 1.0,
    ) -> PositionOrderPlan:
        """Compute ATR-sized Perpetual Futures SHORT entry plan with isolated liquidation guard."""
        allowed, breaker_reason = self.check_circuit_breakers(
            equity=equity,
            peak_equity=peak_equity,
            day_start_equity=day_start_equity,
            kill_switch=kill_switch,
        )
        if not allowed:
            return PositionOrderPlan(approved=False, reason=breaker_reason, symbol=symbol, side="SHORT")

        if open_positions_count >= self.params.max_open_positions:
            return PositionOrderPlan(
                approved=False,
                reason=f"Batas maksimum posisi terbuka ({self.params.max_open_positions}) sudah tercapai.",
                symbol=symbol,
                side="SHORT",
            )

        mult = float(min(1.0, max(0.0, ai_size_multiplier)))
        if mult <= 0.0:
            return PositionOrderPlan(
                approved=False,
                reason="Entry SHORT ditolak oleh validator AI (size_multiplier = 0).",
                symbol=symbol,
                side="SHORT",
            )

        if market_price <= 0.0:
            return PositionOrderPlan(approved=False, reason="Harga pasar tidak valid.", symbol=symbol, side="SHORT")

        lev = max(1, min(5, int(self.params.leverage or 1)))
        effective_entry = market_price * (1.0 - self.params.slippage_rate)
        safe_atr = max(float(atr) if atr and atr > 0 else 0.0, effective_entry * 0.004)
        sl_f = max(0.5, min(2.0, float(sl_mult_factor or 1.0)))
        tp_f = max(0.5, min(2.0, float(tp_mult_factor or 1.0)))
        tp1_f = max(0.5, min(2.0, float(tp1_mult_factor or 1.0)))
        stop_distance = max(safe_atr * self.params.atr_sl_mult * sl_f, effective_entry * 0.008)
        tp_distance = max(safe_atr * self.params.atr_tp_mult * tp_f, stop_distance * 1.2)
        tp1_distance = min(
            max(safe_atr * self.params.atr_tp1_mult * tp1_f, stop_distance * 0.65),
            tp_distance * 0.75,
        )

        stop_loss = effective_entry + stop_distance
        tp1_price = max(effective_entry - tp1_distance, effective_entry * 0.1)
        take_profit = max(effective_entry - tp_distance, effective_entry * 0.05)
        liq_price = effective_entry * (1.0 + 0.90 / lev)

        if stop_loss >= liq_price * 0.98:
            return PositionOrderPlan(
                approved=False,
                reason=(
                    f"Stop-loss SHORT ({stop_loss:.2f}) terlalu dekat harga likuidasi ({liq_price:.2f}) "
                    f"pada leverage {lev}x."
                ),
                symbol=symbol,
                side="SHORT",
            )

        ev_net_pct = 0.0
        kelly_mult = 1.0
        if win_prob is not None:
            ev_res = evaluate_ev_and_kelly(
                win_prob=float(win_prob),
                entry_price=effective_entry,
                stop_loss=stop_loss,
                take_profit=take_profit,
                side="SHORT",
                fee_rate=self.params.fee_rate,
                slippage_rate=self.params.slippage_rate,
                min_ev_edge_pct=self.params.min_ev_edge_pct,
                enable_ev_gate=self.params.enable_ev_gate,
                enable_kelly_sizing=self.params.enable_kelly_sizing,
                kelly_fraction=self.params.kelly_fraction,
                base_risk_per_trade_pct=self.params.risk_per_trade_pct,
                funding_rate=funding_rate,
                is_futures=True,
            )
            ev_net_pct = ev_res.expected_value_pct
            kelly_mult = ev_res.kelly_size_multiplier
            if not ev_res.approved:
                return PositionOrderPlan(
                    approved=False,
                    reason=ev_res.reason,
                    symbol=symbol,
                    side="SHORT",
                    ev_net_pct=ev_net_pct,
                    kelly_multiplier=kelly_mult,
                )

        fx = max(1e-9, float(fx_rate or 1.0))
        risk_budget = equity * self.params.risk_per_trade_pct * mult * kelly_mult
        qty_by_risk = risk_budget / (stop_distance * fx)

        max_notional_cap = equity * self.params.max_position_pct * min(1.0, mult) * lev
        max_cash_notional = (cash * lev) / (1.0 + self.params.fee_rate * lev)
        allowed_notional = min(qty_by_risk * effective_entry * fx, max_notional_cap, max_cash_notional)

        if allowed_notional < self.params.min_order_notional:
            return PositionOrderPlan(
                approved=False,
                reason=f"Ukuran order SHORT (${allowed_notional:.2f}) di bawah batas minimum (${self.params.min_order_notional:.2f}).",
                symbol=symbol,
                side="SHORT",
                ev_net_pct=ev_net_pct,
                kelly_multiplier=kelly_mult,
            )

        qty = allowed_notional / (effective_entry * fx)
        notional = qty * effective_entry * fx
        margin_required = notional / lev
        fee = notional * self.params.fee_rate
        slippage_cost = qty * (market_price - effective_entry) * fx
        actual_risk = qty * (stop_loss - effective_entry) * fx

        return PositionOrderPlan(
            approved=True,
            reason="APPROVED",
            symbol=symbol,
            qty=qty,
            entry_price=effective_entry,
            notional=notional,
            fee=fee,
            slippage_cost=slippage_cost,
            stop_loss=stop_loss,
            tp1_price=tp1_price,
            take_profit=take_profit,
            risk_amount=actual_risk,
            side="SHORT",
            leverage=lev,
            margin_required=margin_required,
            liquidation_price=liq_price,
            ev_net_pct=ev_net_pct,
            kelly_multiplier=kelly_mult,
        )

    def evaluate_partial_tp1(
        self,
        entry_price: float,
        current_stop_loss: float,
        tp1_price: float,
        tp1_hit: bool,
        qty: float,
        bar_high: float,
        side: str = "LONG",
        bar_low: float | None = None,
        fx_rate: float = 1.0,
    ) -> PartialTPCheck:
        """Check whether Partial TP1 should scale out part of position & move SL to Break-Even."""
        is_short = str(side).upper() == "SHORT"
        if is_short:
            check_px = float(bar_low if bar_low is not None else bar_high)
            if (
                not self.params.enable_partial_tp
                or tp1_hit
                or tp1_price <= 0.0
                or tp1_price >= entry_price
                or qty <= 0.0
                or check_px > tp1_price
            ):
                return PartialTPCheck(triggered=False, new_stop_loss=current_stop_loss)
        else:
            if (
                not self.params.enable_partial_tp
                or tp1_hit
                or tp1_price <= entry_price
                or qty <= 0.0
                or bar_high < tp1_price
            ):
                return PartialTPCheck(triggered=False, new_stop_loss=current_stop_loss)

        fx = max(1e-9, float(fx_rate or 1.0))
        ratio = float(min(0.80, max(0.10, self.params.partial_tp_ratio)))
        close_qty = qty * ratio
        remaining_qty = qty - close_qty
        if (
            close_qty * tp1_price * fx < self.params.min_order_notional
            or remaining_qty * tp1_price * fx < self.params.min_order_notional
        ):
            return PartialTPCheck(triggered=False, new_stop_loss=current_stop_loss)

        new_sl = float(current_stop_loss)
        if self.params.move_sl_to_breakeven_on_tp1:
            buf = 2.0 * self.params.fee_rate + self.params.slippage_rate
            if is_short:
                breakeven_sl = entry_price * (1.0 - buf)
                if tp1_price < breakeven_sl < current_stop_loss:
                    new_sl = breakeven_sl
            else:
                breakeven_sl = entry_price * (1.0 + buf)
                if current_stop_loss < breakeven_sl < tp1_price:
                    new_sl = breakeven_sl

        return PartialTPCheck(
            triggered=True,
            close_qty=close_qty,
            remaining_qty=remaining_qty,
            raw_exit_price=tp1_price,
            new_stop_loss=new_sl,
        )

    def update_trailing_stop(
        self,
        entry_price: float,
        current_stop_loss: float,
        highest_price: float,
        current_high: float,
        atr: float,
        side: str = "LONG",
        current_low: float | None = None,
        trailing_mult_factor: float = 1.0,
    ) -> tuple[float, float]:
        """Advance extreme favorable price and tighten trailing stop symmetrically."""
        is_short = str(side).upper() == "SHORT"
        new_sl = float(current_stop_loss)
        safe_atr = max(float(atr) if atr and atr > 0 else 0.0, entry_price * 0.004)
        trail_mult = self.params.trailing_stop_atr_mult * max(0.5, min(2.0, float(trailing_mult_factor or 1.0)))

        if is_short:
            low_px = float(current_low if current_low is not None else current_high)
            prev_lowest = float(highest_price) if highest_price > 0 else entry_price
            new_lowest = min(prev_lowest, low_px)
            if not self.params.trailing_stop_enabled:
                return new_sl, new_lowest
            if new_lowest <= entry_price - safe_atr:
                candidate_sl = new_lowest + trail_mult * safe_atr
                if candidate_sl < new_sl:
                    new_sl = candidate_sl
            return new_sl, new_lowest

        new_highest = max(float(highest_price), float(current_high))
        if not self.params.trailing_stop_enabled:
            return new_sl, new_highest
        if new_highest >= entry_price + safe_atr:
            candidate_sl = new_highest - trail_mult * safe_atr
            if candidate_sl > new_sl:
                new_sl = candidate_sl
        return new_sl, new_highest

    def evaluate_bar_exit(
        self,
        stop_loss: float,
        take_profit: float,
        bar_low: float,
        bar_high: float,
        bar_close: float,
        ml_signal: str = "HOLD",
        side: str = "LONG",
    ) -> ExitCheck:
        """Check intra-bar exits conservatively (Stop-Loss prioritized over Take-Profit)."""
        if str(side).upper() == "SHORT":
            if bar_high >= stop_loss:
                return ExitCheck(should_exit=True, reason="STOP_LOSS", raw_exit_price=stop_loss)
            if bar_low <= take_profit:
                return ExitCheck(should_exit=True, reason="TAKE_PROFIT", raw_exit_price=take_profit)
            if ml_signal == "BUY":
                return ExitCheck(should_exit=True, reason="ML_BUY_EXIT", raw_exit_price=bar_close)
            return ExitCheck(should_exit=False)

        if bar_low <= stop_loss:
            return ExitCheck(should_exit=True, reason="STOP_LOSS", raw_exit_price=stop_loss)
        if bar_high >= take_profit:
            return ExitCheck(should_exit=True, reason="TAKE_PROFIT", raw_exit_price=take_profit)
        if ml_signal == "SELL":
            return ExitCheck(should_exit=True, reason="ML_SELL_SIGNAL", raw_exit_price=bar_close)
        return ExitCheck(should_exit=False)

    def apply_exit_costs(
        self, raw_exit_price: float, qty: float, side: str = "LONG", fx_rate: float = 1.0
    ) -> tuple[float, float, float]:
        """Return (effective_exit_price, fee, slippage_cost) for LONG (sell) or SHORT (buy-to-cover)."""
        fx = max(1e-9, float(fx_rate or 1.0))
        if str(side).upper() == "SHORT":
            effective_exit = raw_exit_price * (1.0 + self.params.slippage_rate)
            notional = qty * effective_exit * fx
            fee = notional * self.params.fee_rate
            slippage_cost = qty * (effective_exit - raw_exit_price) * fx
            return effective_exit, fee, slippage_cost

        effective_exit = raw_exit_price * (1.0 - self.params.slippage_rate)
        proceeds = qty * effective_exit * fx
        fee = proceeds * self.params.fee_rate
        slippage_cost = qty * (raw_exit_price - effective_exit) * fx
        return effective_exit, fee, slippage_cost

    @staticmethod
    def compute_pnl(
        side: str,
        entry_price: float,
        exit_price: float,
        qty: float,
        entry_fee: float,
        exit_fee: float = 0.0,
        margin_used: float | None = None,
        fx_rate: float = 1.0,
    ) -> tuple[float, float]:
        """Return (net_realized_pnl, pnl_pct_on_margin_or_cost)."""
        fx = max(1e-9, float(fx_rate or 1.0))
        if str(side).upper() == "SHORT":
            raw_pnl = (entry_price - exit_price) * qty * fx
        else:
            raw_pnl = (exit_price - entry_price) * qty * fx
        net_pnl = raw_pnl - entry_fee - exit_fee
        base = float(margin_used) if (margin_used and margin_used > 0) else (qty * entry_price * fx + entry_fee)
        pnl_pct = (net_pnl / base * 100.0) if base > 0 else 0.0
        return net_pnl, pnl_pct

    @staticmethod
    def _pearson_return_correlation(ret_a: Any, ret_b: Any, lookback: int = 72) -> float:
        """Compute Pearson correlation over overlapping recent return bars."""
        if ret_a is None or ret_b is None:
            return 0.0
        s_a = pd.Series(ret_a).astype(float).dropna().tail(lookback)
        s_b = pd.Series(ret_b).astype(float).dropna().tail(lookback)
        aligned = pd.concat([s_a.reset_index(drop=True), s_b.reset_index(drop=True)], axis=1).dropna()
        if len(aligned) < 20:
            return 0.0
        a = aligned.iloc[:, 0].to_numpy(dtype=float)
        b = aligned.iloc[:, 1].to_numpy(dtype=float)
        if np.std(a) <= 1e-12 or np.std(b) <= 1e-12:
            return 0.0
        corr = float(np.corrcoef(a, b)[0, 1])
        return corr if np.isfinite(corr) else 0.0

    def evaluate_correlation_and_heat(
        self,
        candidate_symbol: str,
        candidate_side: str,
        candidate_returns: Any,
        open_positions: list[dict[str, Any]],
        returns_by_symbol: dict[str, Any],
        equity: float,
        fx_rates_by_symbol: dict[str, float] | None = None,
    ) -> CorrelationGuardResult:
        """Protect against concentrated correlated bets and excessive open stop-loss portfolio heat."""
        fx_map = fx_rates_by_symbol or {}
        total_risk_usd = 0.0
        for p in open_positions:
            p_side = "SHORT" if str(p.get("side", "LONG")).upper() == "SHORT" else "LONG"
            p_entry = float(p.get("entry_price", 0.0))
            p_sl = float(p.get("stop_loss", 0.0))
            # Profitable trailing stops locked past entry carry zero downside risk heat
            downside_dist = max(0.0, p_sl - p_entry) if p_side == "SHORT" else max(0.0, p_entry - p_sl)
            p_fx = max(1e-9, float(fx_map.get(str(p.get("symbol", "")).upper(), 1.0)))
            total_risk_usd += float(p.get("qty", 0.0)) * downside_dist * p_fx
        portfolio_heat = total_risk_usd / max(float(equity), 1e-9)

        if not self.params.enable_correlation_guard:
            return CorrelationGuardResult(
                allowed=True,
                size_multiplier=1.0,
                max_correlation=0.0,
                correlated_with="",
                portfolio_heat_pct=round(portfolio_heat, 4),
                reason="Correlation guard nonaktif.",
            )

        if open_positions and portfolio_heat >= self.params.max_portfolio_heat_pct:
            return CorrelationGuardResult(
                allowed=False,
                size_multiplier=0.0,
                max_correlation=0.0,
                correlated_with="",
                portfolio_heat_pct=round(portfolio_heat, 4),
                reason=(
                    f"Batas portfolio risk heat tercapai "
                    f"({portfolio_heat:.2%} >= {self.params.max_portfolio_heat_pct:.2%})."
                ),
            )

        cand_sym_u = candidate_symbol.upper().strip()
        cand_side_u = "SHORT" if str(candidate_side).upper() == "SHORT" else "LONG"
        max_signed_corr = 0.0
        corr_sym = ""

        for pos in open_positions:
            p_sym = str(pos.get("symbol", "")).upper().strip()
            if not p_sym or p_sym == cand_sym_u:
                continue
            p_ret = returns_by_symbol.get(p_sym)
            raw_corr = self._pearson_return_correlation(candidate_returns, p_ret)
            p_side = "SHORT" if str(pos.get("side", "LONG")).upper() == "SHORT" else "LONG"
            directional_sign = 1.0 if p_side == cand_side_u else -1.0
            signed_corr = raw_corr * directional_sign
            if signed_corr > max_signed_corr:
                max_signed_corr = signed_corr
                corr_sym = p_sym

        hard_block_thr = min(0.95, float(self.params.max_pair_correlation) + 0.07)
        if corr_sym and max_signed_corr >= hard_block_thr:
            return CorrelationGuardResult(
                allowed=False,
                size_multiplier=0.0,
                max_correlation=round(max_signed_corr, 3),
                correlated_with=corr_sym,
                portfolio_heat_pct=round(portfolio_heat, 4),
                reason=(
                    f"Correlation Guard menolak {cand_sym_u} {cand_side_u}: "
                    f"korelasi searah {max_signed_corr:.2f} terlalu tinggi terhadap {corr_sym}."
                ),
            )

        if corr_sym and max_signed_corr >= float(self.params.max_pair_correlation):
            return CorrelationGuardResult(
                allowed=True,
                size_multiplier=0.5,
                max_correlation=round(max_signed_corr, 3),
                correlated_with=corr_sym,
                portfolio_heat_pct=round(portfolio_heat, 4),
                reason=(
                    f"Korelasi {max_signed_corr:.2f} dengan {corr_sym} — ukuran posisi diturunkan 50%."
                ),
            )

        return CorrelationGuardResult(
            allowed=True,
            size_multiplier=1.0,
            max_correlation=round(max_signed_corr, 3),
            correlated_with=corr_sym,
            portfolio_heat_pct=round(portfolio_heat, 4),
            reason="OK",
        )
