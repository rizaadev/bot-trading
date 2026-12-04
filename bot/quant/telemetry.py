"""Real-time Quant Telemetry: Decision Funnel, Pipeline Status, Watchlist Correlation & Milestones."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import numpy as np
import pandas as pd

FUNNEL_STAGES = (
    ("scanned", "DI-SCAN"),
    ("data_fresh", "DATA SEGAR"),
    ("ml_signal", "SINYAL ML+BAYES"),
    ("vetting_pass", "LOLOS VETTING"),
    ("ev_pass", "LOLOS EV GATE"),
    ("ai_approved", "AI APPROVE"),
    ("risk_pass", "RISK & CORR"),
    ("executed", "TEREKSEKUSI"),
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class DecisionFunnelTracker:
    """Tracks real per-cycle and cumulative session funnel counts with zero fake numbers."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.cycles_count: int = 0
        self.last_cycle: dict[str, int] = {k: 0 for k, _ in FUNNEL_STAGES}
        self.session: dict[str, int] = {k: 0 for k, _ in FUNNEL_STAGES}
        self.rejections: dict[str, int] = {}
        self.last_updated_at: str | None = None

    def begin_cycle(self) -> None:
        self.cycles_count += 1
        self.last_cycle = {k: 0 for k, _ in FUNNEL_STAGES}
        self.last_updated_at = _now_iso()

    def record_stage(self, stage: str, count: int = 1) -> None:
        if stage in self.last_cycle:
            self.last_cycle[stage] += int(count)
            self.session[stage] += int(count)
            self.last_updated_at = _now_iso()

    def record_rejection(self, reason_code: str) -> None:
        key = str(reason_code or "OTHER").upper()
        self.rejections[key] = self.rejections.get(key, 0) + 1
        self.last_updated_at = _now_iso()

    def export_state(self) -> dict[str, Any]:
        return {
            "cycles_count": self.cycles_count,
            "last_cycle": dict(self.last_cycle),
            "session": dict(self.session),
            "rejections": dict(self.rejections),
            "last_updated_at": self.last_updated_at,
        }

    def load_state(self, data: dict[str, Any] | None) -> None:
        if not isinstance(data, dict) or not data:
            return
        self.cycles_count = max(0, int(data.get("cycles_count") or 0))
        raw_last = data.get("last_cycle") or {}
        raw_sess = data.get("session") or {}
        for k, _ in FUNNEL_STAGES:
            self.last_cycle[k] = max(0, int(raw_last.get(k) or 0))
            self.session[k] = max(0, int(raw_sess.get(k) or 0))
        raw_rej = data.get("rejections") or {}
        if isinstance(raw_rej, dict):
            self.rejections = {str(k).upper(): max(0, int(v)) for k, v in raw_rej.items() if int(v or 0) > 0}
        self.last_updated_at = data.get("last_updated_at") or self.last_updated_at

    def to_dict(self) -> dict[str, Any]:
        scanned_sess = max(self.session["scanned"], 0)
        exec_sess = self.session["executed"]
        pass_rate = (exec_sess / scanned_sess * 100.0) if scanned_sess > 0 else 0.0
        stages = [
            {
                "key": key,
                "label": label,
                "last_cycle": self.last_cycle[key],
                "session": self.session[key],
            }
            for key, label in FUNNEL_STAGES
        ]
        return {
            "cycles_count": self.cycles_count,
            "pass_rate_pct": round(pass_rate, 2),
            "stages": stages,
            "rejections": dict(sorted(self.rejections.items(), key=lambda kv: kv[1], reverse=True)),
            "updated_at": self.last_updated_at,
        }


class PipelineStatusTracker:
    """Tracks live status and last telemetry check for each pipeline module."""

    MODULES = (
        ("SCANNER", "Scanner"),
        ("ML_BAYES", "ML + Bayes"),
        ("VETTING", "Vetting"),
        ("EV_KELLY", "EV + Kelly"),
        ("AI_VALIDATOR", "AI Guard"),
        ("RISK_EXEC", "Risk & Exec"),
    )

    def __init__(self) -> None:
        self._items: dict[str, dict[str, Any]] = {
            code: {
                "id": code,
                "label": label,
                "status": "IDLE",  # "IDLE" | "OK" | "WARN" | "BLOCKED"
                "symbol": "--",
                "detail": "Menunggu siklus pertama",
                "updated_at": None,
            }
            for code, label in self.MODULES
        }

    def update(self, module_id: str, status: str, symbol: str, detail: str) -> None:
        key = str(module_id).upper()
        if key not in self._items:
            return
        self._items[key] = {
            "id": key,
            "label": self._items[key]["label"],
            "status": str(status).upper(),
            "symbol": str(symbol or "--"),
            "detail": str(detail or "")[:120],
            "updated_at": _now_iso(),
        }

    def export_state(self) -> dict[str, Any]:
        return {code: dict(self._items[code]) for code, _ in self.MODULES}

    def load_state(self, data: dict[str, Any] | None) -> None:
        if not isinstance(data, dict) or not data:
            return
        for code, label in self.MODULES:
            item = data.get(code)
            if isinstance(item, dict):
                self._items[code] = {
                    "id": code,
                    "label": label,
                    "status": str(item.get("status") or "IDLE").upper(),
                    "symbol": str(item.get("symbol") or "--"),
                    "detail": str(item.get("detail") or "Menunggu siklus pertama")[:120],
                    "updated_at": item.get("updated_at"),
                }

    def to_list(self) -> list[dict[str, Any]]:
        return [dict(self._items[code]) for code, _ in self.MODULES]


def compute_watchlist_correlation_matrix(
    ohlcv_by_symbol: dict[str, pd.DataFrame],
    window: int = 120,
    warn_threshold: float = 0.85,
) -> dict[str, Any]:
    """Compute pairwise Pearson return correlation matrix across active watchlist symbols."""
    symbols = [sym for sym, df in ohlcv_by_symbol.items() if df is not None and len(df) >= 25]
    if len(symbols) < 2:
        return {
            "available": False,
            "symbols": symbols,
            "matrix": [],
            "high_corr_pairs": [],
            "warn_threshold": warn_threshold,
            "updated_at": _now_iso(),
        }

    series_map: dict[str, pd.Series] = {}
    for sym in symbols:
        df = ohlcv_by_symbol[sym].tail(window + 1)
        closes = df["close"].astype(float)
        if "timestamp" in df.columns:
            idx = pd.Index(df["timestamp"].astype(np.int64))
            s = pd.Series(np.log(closes.values / np.maximum(np.roll(closes.values, 1), 1e-12)), index=idx).iloc[1:]
        else:
            s = np.log(closes / closes.shift(1)).dropna()
        series_map[sym] = s

    aligned = pd.DataFrame(series_map).dropna(how="all")
    corr_df = aligned.corr(min_periods=15).fillna(0.0)

    matrix: list[list[float]] = []
    high_pairs: list[dict[str, Any]] = []
    for i, s1 in enumerate(symbols):
        row_vals: list[float] = []
        for j, s2 in enumerate(symbols):
            val = 1.0 if i == j else float(corr_df.loc[s1, s2]) if (s1 in corr_df.index and s2 in corr_df.columns) else 0.0
            if not np.isfinite(val):
                val = 0.0
            val_r = round(val, 3)
            row_vals.append(val_r)
            if j > i and abs(val_r) >= warn_threshold:
                high_pairs.append({"pair_a": s1, "pair_b": s2, "correlation": val_r})
        matrix.append(row_vals)

    high_pairs.sort(key=lambda x: abs(x["correlation"]), reverse=True)
    return {
        "available": True,
        "symbols": symbols,
        "matrix": matrix,
        "high_corr_pairs": high_pairs,
        "warn_threshold": warn_threshold,
        "updated_at": _now_iso(),
    }


def compute_equity_milestones(
    initial_capital: float,
    equity: float,
    peak_equity: float,
    max_total_drawdown_pct: float = 0.15,
) -> dict[str, Any]:
    """Compute real equity growth multiple milestones and drawdown safety utilization."""
    cap = max(float(initial_capital), 1.0)
    eq = max(float(equity), 0.0)
    peak = max(float(peak_equity), cap, eq)
    multiple = eq / cap
    dd_pct = ((peak - eq) / peak * 100.0) if peak > 0 else 0.0
    max_dd_limit_pct = max(float(max_total_drawdown_pct) * 100.0, 1.0)
    dd_used_ratio_pct = min(100.0, max(0.0, (dd_pct / max_dd_limit_pct) * 100.0))

    targets = [1.05, 1.10, 1.25, 1.50, 2.00]
    milestones = []
    next_target_mult = targets[-1]
    next_target_equity = cap * targets[-1]
    found_next = False
    for m in targets:
        t_eq = cap * m
        reached = eq >= t_eq
        if not reached and not found_next:
            next_target_mult = m
            next_target_equity = t_eq
            found_next = True
        milestones.append(
            {
                "multiple": m,
                "label": f"{m:.2f}x",
                "target_equity": round(t_eq, 2),
                "reached": reached,
            }
        )

    # Progress between 1.00x and next_target (or previous milestone and next milestone)
    prev_eq = cap
    for ms in milestones:
        if ms["reached"]:
            prev_eq = ms["target_equity"]
        else:
            break
    span = max(next_target_equity - prev_eq, 1.0)
    progress_to_next_pct = (
        100.0 if not found_next else max(0.0, min(100.0, (eq - prev_eq) / span * 100.0))
    )

    return {
        "initial_capital": round(cap, 2),
        "equity": round(eq, 2),
        "current_multiple": round(multiple, 4),
        "next_target_multiple": next_target_mult,
        "next_target_equity": round(next_target_equity, 2),
        "amount_to_next": round(max(0.0, next_target_equity - eq), 2),
        "progress_to_next_pct": round(progress_to_next_pct, 1),
        "milestones": milestones,
        "drawdown_pct": round(dd_pct, 2),
        "max_drawdown_limit_pct": round(max_dd_limit_pct, 2),
        "drawdown_budget_used_pct": round(dd_used_ratio_pct, 1),
    }
