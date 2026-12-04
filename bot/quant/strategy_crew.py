"""Multi-Strategy Crew allocator, sleeve weights, auto-throttling & per-strategy PnL attribution."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

CREW_DEFINITIONS: dict[str, dict[str, Any]] = {
    "TREND_RIDER": {
        "id": "TREND_RIDER",
        "name": "Trend Rider",
        "role": "Momentum Tren & Pullback",
        "regimes": ["TRENDING_UP", "TRENDING_DOWN"],
        "sleeve_weight": 0.20,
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
        "sleeve_weight": 0.15,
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
        "sleeve_weight": 0.11,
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
        "sleeve_weight": 0.11,
        "base_size_mult": 0.85,
        "sl_mult_factor": 0.90,
        "tp_mult_factor": 1.10,
        "tp1_mult_factor": 0.90,
        "trailing_mult_factor": 0.90,
    },
    "COMPRESSION_BREAKOUT": {
        "id": "COMPRESSION_BREAKOUT",
        "name": "Squeeze Coil",
        "role": "Kompresi Volatilitas & Pra-Breakout",
        "regimes": ["SQUEEZE_COIL"],
        "sleeve_weight": 0.11,
        "base_size_mult": 0.95,
        "sl_mult_factor": 0.85,
        "tp_mult_factor": 1.50,
        "tp1_mult_factor": 1.10,
        "trailing_mult_factor": 1.30,
    },
    "MTF_CONFLUENCE": {
        "id": "MTF_CONFLUENCE",
        "name": "MTF Sniper",
        "role": "Konfluensi Multi-Timeframe Bersih",
        "regimes": ["MTF_ALIGNED"],
        "sleeve_weight": 0.11,
        "base_size_mult": 1.05,
        "sl_mult_factor": 1.00,
        "tp_mult_factor": 1.40,
        "tp1_mult_factor": 1.15,
        "trailing_mult_factor": 1.25,
    },
    "RELATIVE_ALPHA": {
        "id": "RELATIVE_ALPHA",
        "name": "Relative Alpha",
        "role": "Rotasi Kekuatan Relatif vs BTC",
        "regimes": ["RS_ROTATION"],
        "sleeve_weight": 0.08,
        "base_size_mult": 0.92,
        "sl_mult_factor": 0.95,
        "tp_mult_factor": 1.25,
        "tp1_mult_factor": 1.05,
        "trailing_mult_factor": 1.10,
    },
    "ORDERFLOW_OBI": {
        "id": "ORDERFLOW_OBI",
        "name": "Orderflow OBI",
        "role": "Momentum Imbalance Order Book",
        "regimes": ["OBI_IMBALANCE"],
        "sleeve_weight": 0.07,
        "base_size_mult": 0.85,
        "sl_mult_factor": 0.80,
        "tp_mult_factor": 0.95,
        "tp1_mult_factor": 0.72,
        "trailing_mult_factor": 0.75,
    },
    "POST_MACRO_DRIFT": {
        "id": "POST_MACRO_DRIFT",
        "name": "Post-Macro Drift",
        "role": "Ekspansi Arah Pasca-Rilis Makro",
        "regimes": ["POST_MACRO"],
        "sleeve_weight": 0.06,
        "base_size_mult": 0.78,
        "sl_mult_factor": 1.20,
        "tp_mult_factor": 1.45,
        "tp1_mult_factor": 1.05,
        "trailing_mult_factor": 1.20,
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


def _num(mapping: dict[str, Any] | None, *keys: str, default: float = 0.0) -> float:
    """Safely extract first finite numeric value from mapping across candidate keys."""
    if not mapping:
        return float(default)
    for k in keys:
        raw = mapping.get(k)
        if raw is None:
            continue
        try:
            v = float(raw)
            if math.isfinite(v):
                return v
        except (TypeError, ValueError):
            continue
    return float(default)


def map_regime_to_strategy(
    regime: str,
    signal: str,
    derivatives: dict[str, Any] | None = None,
    technicals: dict[str, Any] | None = None,
    orderbook: dict[str, Any] | None = None,
    macro_post_event: dict[str, Any] | bool | None = None,
) -> str:
    """Assign a specialist Crew strategy based on regime, derivatives, MTF alpha, OBI, & macro drift."""
    sig = str(signal or "HOLD").upper()
    reg = str(regime or "SIDEWAYS").upper()

    fr = 0.0
    oi_chg = 0.0
    if derivatives:
        fr = _num(derivatives, "funding_rate", default=math.nan)
        if not math.isfinite(fr):
            pct = _num(derivatives, "funding_rate_pct", default=0.0)
            fr = pct / 100.0
        oi_chg = _num(derivatives, "oi_change_24h", default=math.nan)
        if not math.isfinite(oi_chg):
            oi_chg = _num(derivatives, "oi_change_24h_pct", default=0.0) / 100.0
        fng = _num(derivatives, "fear_greed_index", "fear_greed_value", default=50.0)

        # 1. Derivatives Contrarian fires on extreme funding or sentiment capitulation/euphoria
        if sig == "BUY" and (fr <= -0.0005 or fng <= 22.0):
            return "DERIVATIVES_CONTRARIAN"
        if sig == "SELL" and (fr >= 0.0006 or fng >= 80.0):
            return "DERIVATIVES_CONTRARIAN"

    # 2. Post-Macro Drift: capture directional drift with wider SL right after blackout lifts
    if macro_post_event and sig in ("BUY", "SELL"):
        return "POST_MACRO_DRIFT"

    # 3. Orderflow OBI Imbalance: tight book with heavy depth skew matching signal direction
    obi = 0.0
    if orderbook and orderbook.get("obi") is not None:
        obi = _num(orderbook, "obi", default=0.0)
        spread = _num(orderbook, "spread_pct", default=0.0)
        if spread <= 0.0015:
            if sig == "BUY" and obi >= 0.35:
                return "ORDERFLOW_OBI"
            if sig == "SELL" and obi <= -0.35:
                return "ORDERFLOW_OBI"

    # 4. Volatility Compression Squeeze (tight BB + quiet realized vol + volume/OI/OBI buildup)
    if technicals and sig in ("BUY", "SELL") and reg != "HIGH_VOLATILITY":
        bb_width = _num(technicals, "bb_width", default=0.0)
        vol_ratio = _num(technicals, "vol_regime_ratio", default=1.0)
        vol_z = _num(technicals, "vol_zscore_20", default=0.0)
        buildup = (
            vol_z >= 0.5
            or abs(oi_chg) >= 0.015
            or (sig == "BUY" and obi >= 0.15)
            or (sig == "SELL" and obi <= -0.15)
        )
        if 0.0 < bb_width <= 0.032 and vol_ratio <= 0.80 and buildup:
            return "COMPRESSION_BREAKOUT"

    # 5. High-Volatility Expansion
    if reg == "HIGH_VOLATILITY":
        return "BREAKOUT_MOMENTUM"

    # 6. Multi-Timeframe Confluence (4x + 16x EMAs aligned with clean trend efficiency)
    if technicals and reg in ("TRENDING_UP", "TRENDING_DOWN"):
        mtf_4x = _num(technicals, "mtf_4x_ema_trend", default=math.nan)
        if not math.isfinite(mtf_4x):
            mtf_4x = _num(technicals, "mtf_trend_bps", default=0.0) / 10000.0
        mtf_16x = _num(technicals, "mtf_16x_ema_trend", default=0.0)
        eff_ratio = _num(technicals, "efficiency_ratio_14", "efficiency_ratio", default=0.5)
        if eff_ratio >= 0.42:
            if sig == "BUY" and reg == "TRENDING_UP" and mtf_4x > 0.002 and mtf_16x > 0.002:
                return "MTF_CONFLUENCE"
            if sig == "SELL" and reg == "TRENDING_DOWN" and mtf_4x < -0.002 and mtf_16x < -0.002:
                return "MTF_CONFLUENCE"

    # 7. Cross-Asset Relative Alpha vs BTC
    if technicals and sig in ("BUY", "SELL"):
        btc_rs = _num(technicals, "btc_rel_strength_12", default=0.0)
        if sig == "BUY" and btc_rs >= 0.015:
            return "RELATIVE_ALPHA"
        if sig == "SELL" and btc_rs <= -0.015:
            return "RELATIVE_ALPHA"

    # 8. Standard Trending / 9. Mean-Reversion Fallback
    if reg in ("TRENDING_UP", "TRENDING_DOWN"):
        return "TREND_RIDER"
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
    technicals: dict[str, Any] | None = None,
    orderbook: dict[str, Any] | None = None,
    macro_post_event: dict[str, Any] | bool | None = None,
) -> CrewSelection:
    """Select active crew strategy and compute auto-throttled size multiplier."""
    strat_id = map_regime_to_strategy(
        regime,
        signal,
        derivatives,
        technicals=technicals,
        orderbook=orderbook,
        macro_post_event=macro_post_event,
    )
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
