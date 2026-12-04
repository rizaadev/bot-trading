"""Multi-Strategy Crew allocator, sleeve weights, auto-throttling & per-strategy PnL attribution."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

CREW_DEFINITIONS: dict[str, dict[str, Any]] = {
    "TREND_RIDER": {
        "id": "TREND_RIDER",
        "name": "Trend Rider",
        "role": "Momentum Tren & Pullback",
        "regimes": ["TRENDING_UP", "TRENDING_DOWN"],
        "sleeve_weight": 0.35,
        "base_size_mult": 1.00,
        "sl_mult_factor": 1.05,
        "tp_mult_factor": 1.25,
        "tp1_mult_factor": 1.10,
        "trailing_mult_factor": 1.15,
    },
    "DIP_HUNTER": {
        "id": "DIP_HUNTER",
        "name": "Dip Hunter",
        "role": "Mean-Reversion & Range Bounce",
        "regimes": ["SIDEWAYS"],
        "sleeve_weight": 0.25,
        "base_size_mult": 0.90,
        "sl_mult_factor": 0.85,
        "tp_mult_factor": 0.78,
        "tp1_mult_factor": 0.78,
        "trailing_mult_factor": 0.80,
    },
    "BREAKOUT_MOMENTUM": {
        "id": "BREAKOUT_MOMENTUM",
        "name": "Breakout Momentum",
        "role": "Volatilitas Tinggi & Ekspansi Range",
        "regimes": ["HIGH_VOLATILITY"],
        "sleeve_weight": 0.20,
        "base_size_mult": 0.75,
        "sl_mult_factor": 1.25,
        "tp_mult_factor": 1.35,
        "tp1_mult_factor": 1.15,
        "trailing_mult_factor": 1.25,
    },
    "DERIVATIVES_CONTRARIAN": {
        "id": "DERIVATIVES_CONTRARIAN",
        "name": "Deriv Contrarian",
        "role": "Squeeze Funding & Ekstrem Sentimen",
        "regimes": ["FUNDING_EXTREME"],
        "sleeve_weight": 0.20,
        "base_size_mult": 0.85,
        "sl_mult_factor": 0.90,
        "tp_mult_factor": 1.10,
        "tp1_mult_factor": 0.90,
        "trailing_mult_factor": 0.90,
    },
}


def get_crew_sl_tp_factors(strategy_id: str | None) -> dict[str, float]:
    """Return dynamic SL/TP/TP1/Trailing ATR multiplier factors for a Crew strategy."""
    key = str(strategy_id or "TREND_RIDER").strip().upper()
    meta = CREW_DEFINITIONS.get(key)
    if not meta:
        return {
            "sl_mult_factor": 1.0,
            "tp_mult_factor": 1.0,
            "tp1_mult_factor": 1.0,
            "trailing_mult_factor": 1.0,
        }
    return {
        "sl_mult_factor": float(meta["sl_mult_factor"]),
        "tp_mult_factor": float(meta["tp_mult_factor"]),
        "tp1_mult_factor": float(meta["tp1_mult_factor"]),
        "trailing_mult_factor": float(meta["trailing_mult_factor"]),
    }


@dataclass
class CrewSelection:
    strategy_id: str
    strategy_name: str
    role: str
    sleeve_weight: float
    size_multiplier: float
    status: str  # "ACTIVE" | "THROTTLED" | "PAUSED"
    allowed: bool
    reason: str
    sl_mult_factor: float = 1.0
    tp_mult_factor: float = 1.0
    tp1_mult_factor: float = 1.0
    trailing_mult_factor: float = 1.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "strategy_id": self.strategy_id,
            "strategy_name": self.strategy_name,
            "role": self.role,
            "sleeve_weight": self.sleeve_weight,
            "size_multiplier": round(self.size_multiplier, 3),
            "status": self.status,
            "allowed": self.allowed,
            "reason": self.reason,
            "sl_mult_factor": round(self.sl_mult_factor, 2),
            "tp_mult_factor": round(self.tp_mult_factor, 2),
            "tp1_mult_factor": round(self.tp1_mult_factor, 2),
            "trailing_mult_factor": round(self.trailing_mult_factor, 2),
        }


def map_regime_to_strategy(
    regime: str,
    signal: str,
    derivatives: dict[str, Any] | None = None,
) -> str:
    """Assign a specialist Crew strategy based on market regime and derivatives setup."""
    if derivatives:
        fr_raw = derivatives.get("funding_rate")
        if fr_raw is None and derivatives.get("funding_rate_pct") is not None:
            fr_raw = float(derivatives["funding_rate_pct"]) / 100.0
        fng_raw = derivatives.get("fear_greed_index")
        if fng_raw is None:
            fng_raw = derivatives.get("fear_greed_value")
        fr = float(fr_raw or 0.0)
        fng = float(fng_raw if fng_raw is not None else 50.0)
        # Derivatives Contrarian fires when signal aligns with a squeeze/capitulation setup
        if signal == "BUY" and (fr <= -0.0005 or fng <= 22.0):
            return "DERIVATIVES_CONTRARIAN"
        if signal == "SELL" and (fr >= 0.0006 or fng >= 80.0):
            return "DERIVATIVES_CONTRARIAN"

    reg = str(regime or "SIDEWAYS").upper()
    if reg in ("TRENDING_UP", "TRENDING_DOWN"):
        return "TREND_RIDER"
    if reg == "HIGH_VOLATILITY":
        return "BREAKOUT_MOMENTUM"
    return "DIP_HUNTER"


def _compute_strategy_health(strategy_trades: list[dict[str, Any]]) -> tuple[str, float, str]:
    """Evaluate rolling health of a strategy: ACTIVE, THROTTLED (0.5x), or PAUSED."""
    if not strategy_trades:
        return "ACTIVE", 1.0, "Siap eksekusi (belum ada histori loss)"

    # strategy_trades assumed newest-first (as returned by db.get_trades)
    consec_losses = 0
    for t in strategy_trades:
        if float(t.get("realized_pnl") or 0.0) < 0.0:
            consec_losses += 1
        else:
            break

    recent = strategy_trades[:10]
    wins = sum(1 for t in recent if float(t.get("realized_pnl") or 0.0) > 0.0)
    win_rate = wins / len(recent)
    net_pnl = sum(float(t.get("realized_pnl") or 0.0) for t in recent)

    if consec_losses >= 4 and net_pnl < 0.0:
        return "PAUSED", 0.0, f"Auto-pause: {consec_losses}x loss beruntun (PnL ${net_pnl:+.2f})"
    if (consec_losses >= 3) or (len(recent) >= 5 and win_rate < 0.25 and net_pnl < 0.0):
        return (
            "THROTTLED",
            0.50,
            f"Auto-throttle 0.5× (streak {consec_losses} loss, WR {win_rate * 100:.0f}%)",
        )
    return "ACTIVE", 1.0, f"Sehat (WR {win_rate * 100:.0f}% dari {len(recent)} trade terakhir)"


def select_crew_strategy(
    regime: str,
    signal: str,
    derivatives: dict[str, Any] | None = None,
    all_trades: list[dict[str, Any]] | None = None,
    enabled: bool = True,
) -> CrewSelection:
    """Select active crew strategy and compute auto-throttled size multiplier."""
    strat_id = map_regime_to_strategy(regime, signal, derivatives)
    meta = CREW_DEFINITIONS[strat_id]

    if not enabled:
        return CrewSelection(
            strategy_id=strat_id,
            strategy_name=meta["name"],
            role=meta["role"],
            sleeve_weight=meta["sleeve_weight"],
            size_multiplier=1.0,
            status="ACTIVE",
            allowed=True,
            reason="Crew auto-throttle nonaktif (ukuran & SL/TP standar 1.0×).",
            sl_mult_factor=1.0,
            tp_mult_factor=1.0,
            tp1_mult_factor=1.0,
            trailing_mult_factor=1.0,
        )

    strat_trades = [
        t for t in (all_trades or []) if str(t.get("strategy_id") or "TREND_RIDER").upper() == strat_id
    ]
    status, health_mult, reason = _compute_strategy_health(strat_trades)
    final_mult = meta["base_size_mult"] * health_mult
    return CrewSelection(
        strategy_id=strat_id,
        strategy_name=meta["name"],
        role=meta["role"],
        sleeve_weight=meta["sleeve_weight"],
        size_multiplier=final_mult,
        status=status,
        allowed=(status != "PAUSED"),
        reason=reason,
        sl_mult_factor=float(meta["sl_mult_factor"]),
        tp_mult_factor=float(meta["tp_mult_factor"]),
        tp1_mult_factor=float(meta["tp1_mult_factor"]),
        trailing_mult_factor=float(meta["trailing_mult_factor"]),
    )


def build_crew_overview(
    trades: list[dict[str, Any]],
    open_positions: list[dict[str, Any]],
    latest_scans: dict[str, dict[str, Any]],
    enabled: bool = True,
) -> list[dict[str, Any]]:
    """Build live telemetry cards for every strategy in the Crew."""
    overview: list[dict[str, Any]] = []
    for strat_id, meta in CREW_DEFINITIONS.items():
        s_trades = [
            t for t in trades if str(t.get("strategy_id") or "TREND_RIDER").upper() == strat_id
        ]
        s_pos = [
            p for p in open_positions if str(p.get("strategy_id") or "TREND_RIDER").upper() == strat_id
        ]
        wins = [t for t in s_trades if float(t.get("realized_pnl") or 0.0) > 0.0]
        losses = [t for t in s_trades if float(t.get("realized_pnl") or 0.0) <= 0.0]
        tot_pnl = sum(float(t.get("realized_pnl") or 0.0) for t in s_trades)
        gp = sum(float(t.get("realized_pnl") or 0.0) for t in wins)
        gl = abs(sum(float(t.get("realized_pnl") or 0.0) for t in losses))
        pf = (gp / gl) if gl > 0 else (gp if gp > 0 else 0.0)
        wr = (len(wins) / len(s_trades) * 100.0) if s_trades else 0.0

        status, health_mult, health_note = (
            _compute_strategy_health(s_trades) if enabled else ("ACTIVE", 1.0, "Mode statis")
        )
        watching_syms = [
            sym
            for sym, sc in latest_scans.items()
            if str(sc.get("crew_strategy") or "").upper() == strat_id
        ]
        overview.append(
            {
                "id": strat_id,
                "name": meta["name"],
                "role": meta["role"],
                "regimes": list(meta["regimes"]),
                "sleeve_weight_pct": round(meta["sleeve_weight"] * 100.0, 1),
                "sl_mult_factor": float(meta["sl_mult_factor"]),
                "tp_mult_factor": float(meta["tp_mult_factor"]),
                "trailing_mult_factor": float(meta["trailing_mult_factor"]),
                "effective_size_mult": round(meta["base_size_mult"] * health_mult, 2),
                "status": status,
                "health_note": health_note,
                "open_positions": len(s_pos),
                "holding_symbols": [p["symbol"] for p in s_pos],
                "watching_symbols": watching_syms,
                "trades": len(s_trades),
                "wins": len(wins),
                "win_rate_pct": round(wr, 1),
                "total_pnl": round(tot_pnl, 2),
                "profit_factor": round(pf, 2),
            }
        )
    return overview
