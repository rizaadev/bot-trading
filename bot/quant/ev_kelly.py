"""Expected Value (EV_net) entry gate and Fractional Kelly position sizing."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any


@dataclass
class EVEvaluation:
    approved: bool
    expected_value_pct: float
    gross_edge_pct: float
    total_cost_pct: float
    win_prob: float
    reward_pct: float
    risk_pct: float
    rr_ratio: float
    kelly_raw_fraction: float
    kelly_applied_fraction: float
    kelly_size_multiplier: float
    ev_gate_enabled: bool
    kelly_enabled: bool
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "approved": self.approved,
            "expected_value_pct": round(self.expected_value_pct * 100.0, 4),
            "gross_edge_pct": round(self.gross_edge_pct * 100.0, 4),
            "total_cost_pct": round(self.total_cost_pct * 100.0, 4),
            "win_prob": round(self.win_prob, 4),
            "reward_pct": round(self.reward_pct * 100.0, 3),
            "risk_pct": round(self.risk_pct * 100.0, 3),
            "rr_ratio": round(self.rr_ratio, 3),
            "kelly_raw_fraction": round(self.kelly_raw_fraction, 4),
            "kelly_applied_fraction": round(self.kelly_applied_fraction, 4),
            "kelly_size_multiplier": round(self.kelly_size_multiplier, 3),
            "ev_gate_enabled": self.ev_gate_enabled,
            "kelly_enabled": self.kelly_enabled,
            "reason": self.reason,
        }


def compute_side_win_prob(
    prob_up: float,
    side: str = "LONG",
    model_metrics: dict[str, Any] | None = None,
) -> float:
    """Map P(long_tp) to side-specific win probability without asymmetric triple-barrier SHORT inflation."""
    p_up = max(0.01, min(0.99, float(prob_up)))
    if str(side).upper() != "SHORT":
        return p_up

    metrics = model_metrics if isinstance(model_metrics, dict) else {}
    labeling_mode = str(metrics.get("labeling_mode") or "").lower()
    raw_pos_rate = metrics.get("positive_rate")
    if labeling_mode == "triple_barrier" and raw_pos_rate is not None:
        try:
            pos_rate = float(raw_pos_rate)
            if math.isfinite(pos_rate) and 0.05 < pos_rate < 0.45:
                # Under asymmetric triple-barrier (e.g. TP > SL), 1 - P(long_tp) includes sideways expiries.
                # Center neutral SHORT probability at 0.50 when prob_up == base positive_rate.
                return max(0.05, min(0.90, 0.50 + (pos_rate - p_up)))
        except (TypeError, ValueError):
            pass
    return max(0.01, min(0.99, 1.0 - p_up))


def evaluate_ev_and_kelly(
    win_prob: float,
    entry_price: float,
    stop_loss: float,
    take_profit: float,
    side: str = "LONG",
    fee_rate: float = 0.001,
    slippage_rate: float = 0.0005,
    min_ev_edge_pct: float = 0.0005,
    enable_ev_gate: bool = True,
    enable_kelly_sizing: bool = False,
    kelly_fraction: float = 0.25,
    base_risk_per_trade_pct: float = 0.015,
    funding_rate: float = 0.0,
    horizon_bars: int = 4,
    is_futures: bool = False,
) -> EVEvaluation:
    """Evaluate EV_net = p*R_tp - (1-p)*R_sl - c_total and optional Fractional Kelly sizing."""
    entry = max(float(entry_price), 1e-9)
    p = max(0.01, min(0.99, float(win_prob)))
    clean_side = "SHORT" if str(side).upper() == "SHORT" else "LONG"

    if clean_side == "SHORT":
        risk_pct = max(abs(float(stop_loss) - entry) / entry, 1e-5)
        reward_pct = max(abs(entry - float(take_profit)) / entry, 1e-5)
        signed_funding = -float(funding_rate or 0.0)
    else:
        risk_pct = max(abs(entry - float(stop_loss)) / entry, 1e-5)
        reward_pct = max(abs(float(take_profit) - entry) / entry, 1e-5)
        signed_funding = float(funding_rate or 0.0)

    rr_ratio = reward_pct / risk_pct

    # Round-trip fee + slippage + estimated holding funding cost (futures only)
    est_funding_cost = max(0.0, signed_funding) * (max(1, int(horizon_bars)) / 8.0) if is_futures else 0.0
    total_cost_pct = max(0.0, 2.0 * (float(fee_rate) + float(slippage_rate)) + est_funding_cost)

    gross_edge_pct = p * reward_pct - (1.0 - p) * risk_pct
    ev_net_pct = gross_edge_pct - total_cost_pct

    # Optimal Kelly risk fraction f* = (p * b - (1 - p)) / b where b = net_win / net_loss
    net_win = max(1e-6, reward_pct - total_cost_pct)
    net_loss = max(1e-6, risk_pct + total_cost_pct)
    b_odds = net_win / net_loss
    kelly_raw = max(0.0, (p * b_odds - (1.0 - p)) / max(b_odds, 1e-6))
    k_frac = max(0.05, min(1.0, float(kelly_fraction)))
    kelly_applied = kelly_raw * k_frac

    if enable_kelly_sizing:
        base_r = max(float(base_risk_per_trade_pct), 0.002)
        if kelly_applied <= 0.0:
            kelly_mult = 0.0 if enable_ev_gate else 0.25
        else:
            # Smoothly scale relative to base risk budget, bounded [0.25, 1.50]
            kelly_mult = max(0.25, min(1.50, kelly_applied / base_r))
    else:
        kelly_mult = 1.0

    approved = True
    reason = (
        f"EV_net +{ev_net_pct * 100:.2f}% (p={p:.1%}, R:R={rr_ratio:.2f}, biaya={total_cost_pct * 100:.2f}%)"
    )

    if enable_ev_gate and (not math.isfinite(ev_net_pct) or ev_net_pct < float(min_ev_edge_pct)):
        approved = False
        reason = (
            f"EV Gate menolak entry: EV_net {ev_net_pct * 100:+.2f}% < batas minimum "
            f"+{float(min_ev_edge_pct) * 100:.2f}% (p={p:.1%}, R:R={rr_ratio:.2f}, biaya={total_cost_pct * 100:.2f}%)."
        )

    return EVEvaluation(
        approved=approved,
        expected_value_pct=ev_net_pct,
        gross_edge_pct=gross_edge_pct,
        total_cost_pct=total_cost_pct,
        win_prob=p,
        reward_pct=reward_pct,
        risk_pct=risk_pct,
        rr_ratio=rr_ratio,
        kelly_raw_fraction=kelly_raw,
        kelly_applied_fraction=kelly_applied,
        kelly_size_multiplier=kelly_mult,
        ev_gate_enabled=enable_ev_gate,
        kelly_enabled=enable_kelly_sizing,
        reason=reason,
    )
