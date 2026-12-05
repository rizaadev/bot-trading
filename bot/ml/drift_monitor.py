"""Model drift monitoring and scheduled auto-retraining evaluator."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import numpy as np
import pandas as pd

from bot.data.market_data import TIMEFRAME_MS
from bot.database import Database

logger = logging.getLogger(__name__)


@dataclass
class DriftAssessment:
    symbol: str
    timeframe: str
    status: str  # "HEALTHY" | "RETRAIN_DUE" | "DRIFT_DETECTED" | "NO_MODEL"
    should_retrain: bool
    trigger_reason: str
    model_age_days: float
    baseline_oos_auc: float
    baseline_oos_accuracy: float
    evaluated_predictions: int
    live_accuracy: float | None
    accuracy_drop: float | None
    brier_score: float | None
    message: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "timeframe": self.timeframe,
            "status": self.status,
            "should_retrain": self.should_retrain,
            "trigger_reason": self.trigger_reason,
            "model_age_days": round(self.model_age_days, 2),
            "baseline_oos_auc": round(self.baseline_oos_auc, 4),
            "baseline_oos_accuracy": round(self.baseline_oos_accuracy, 4),
            "evaluated_predictions": self.evaluated_predictions,
            "live_accuracy": round(self.live_accuracy, 4) if self.live_accuracy is not None else None,
            "accuracy_drop": round(self.accuracy_drop, 4) if self.accuracy_drop is not None else None,
            "brier_score": round(self.brier_score, 4) if self.brier_score is not None else None,
            "message": self.message,
        }


class ModelDriftMonitor:
    """Tracks live prediction accuracy against OOS baseline and triggers scheduled/drift retraining."""

    def __init__(
        self,
        db: Database,
        retrain_interval_days: int = 7,
        drift_accuracy_drop_pct: float = 0.08,
        min_evaluated_predictions: int = 12,
    ) -> None:
        self.db = db
        self.retrain_interval_days = int(retrain_interval_days)
        self.drift_accuracy_drop_pct = float(drift_accuracy_drop_pct)
        self.min_evaluated_predictions = int(min_evaluated_predictions)

    def record_prediction(
        self,
        symbol: str,
        timeframe: str,
        bar_timestamp: int,
        entry_price: float,
        prob_up: float,
        horizon_bars: int,
        target_return_pct: float,
    ) -> None:
        if bar_timestamp <= 0 or entry_price <= 0:
            return
        self.db.record_prediction_outcome(
            symbol=symbol,
            timeframe=timeframe,
            bar_timestamp=bar_timestamp,
            entry_price=entry_price,
            prob_up=prob_up,
            horizon_bars=horizon_bars,
            target_return_pct=target_return_pct,
        )

    def evaluate_pending_predictions(
        self, symbol: str, timeframe: str, ohlcv_df: pd.DataFrame
    ) -> int:
        """Resolve past predictions once horizon_bars have elapsed on closed market candles."""
        pending = self.db.get_pending_predictions(symbol, timeframe)
        if not pending or ohlcv_df.empty:
            return 0

        sorted_df = ohlcv_df.sort_values("timestamp").reset_index(drop=True)
        step_ms = TIMEFRAME_MS.get(timeframe, 3_600_000)
        ts_arr = sorted_df["timestamp"].to_numpy(dtype=np.int64)
        close_arr = sorted_df["close"].to_numpy(dtype=float)

        resolved = 0
        for row in pending:
            target_ts = int(row["bar_timestamp"]) + int(row["horizon_bars"]) * step_ms
            if target_ts < int(ts_arr[0]):
                continue
            idx = int(np.searchsorted(ts_arr, target_ts, side="left"))
            if idx >= len(ts_arr) - 1:
                continue
            if abs(int(ts_arr[idx]) - target_ts) > step_ms:
                continue
            actual_price = float(close_arr[idx])
            entry_price = float(row["entry_price"])
            ret = (actual_price / entry_price - 1.0) if entry_price > 0 else 0.0
            actual_up = 1 if ret > float(row["target_return_pct"]) else 0
            is_correct = 1 if actual_up == int(row["predicted_up"]) else 0
            self.db.mark_prediction_evaluated(
                prediction_id=int(row["id"]),
                actual_price=actual_price,
                actual_up=actual_up,
                is_correct=is_correct,
            )
            resolved += 1
        return resolved

    def assess_health(
        self,
        symbol: str,
        timeframe: str,
        model_metrics: dict[str, Any] | None,
    ) -> DriftAssessment:
        """Determine whether a model is healthy, due for scheduled retrain, or experiencing drift."""
        sym = symbol.upper()
        if not model_metrics:
            return DriftAssessment(
                symbol=sym,
                timeframe=timeframe,
                status="NO_MODEL",
                should_retrain=True,
                trigger_reason="INITIAL_TRAIN",
                model_age_days=0.0,
                baseline_oos_auc=0.0,
                baseline_oos_accuracy=0.0,
                evaluated_predictions=0,
                live_accuracy=None,
                accuracy_drop=None,
                brier_score=None,
                message=f"Model {sym} ({timeframe}) belum pernah dilatih.",
            )

        trained_at_raw = model_metrics.get("trained_at", "")
        age_days = 0.0
        if trained_at_raw:
            try:
                dt = datetime.fromisoformat(trained_at_raw)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                age_days = max(0.0, (datetime.now(timezone.utc) - dt).total_seconds() / 86400.0)
            except ValueError:
                logger.warning("Corrupt trained_at timestamp for %s (%s); flagging retrain.", sym, timeframe)
                age_days = float(self.retrain_interval_days)

        base_auc = float(model_metrics.get("oos_roc_auc", 0.5))
        base_acc = float(model_metrics.get("oos_accuracy", 0.5))

        evaluated = self.db.get_evaluated_predictions(sym, timeframe, limit=80)
        n_eval = len(evaluated)
        live_acc: float | None = None
        acc_drop: float | None = None
        brier: float | None = None

        if n_eval > 0:
            live_acc = float(np.mean([int(r["is_correct"]) for r in evaluated]))
            acc_drop = base_acc - live_acc
            brier = float(
                np.mean([(float(r["prob_up"]) - float(r["actual_up"])) ** 2 for r in evaluated])
            )

        if n_eval >= self.min_evaluated_predictions and acc_drop is not None and acc_drop >= self.drift_accuracy_drop_pct:
            return DriftAssessment(
                symbol=sym,
                timeframe=timeframe,
                status="DRIFT_DETECTED",
                should_retrain=True,
                trigger_reason="DRIFT",
                model_age_days=age_days,
                baseline_oos_auc=base_auc,
                baseline_oos_accuracy=base_acc,
                evaluated_predictions=n_eval,
                live_accuracy=live_acc,
                accuracy_drop=acc_drop,
                brier_score=brier,
                message=(
                    f"Drift terdeteksi pada {sym}: akurasi live ({live_acc:.1%}) turun "
                    f"{acc_drop:.1%} dari baseline OOS ({base_acc:.1%})."
                ),
            )

        if age_days >= self.retrain_interval_days:
            return DriftAssessment(
                symbol=sym,
                timeframe=timeframe,
                status="RETRAIN_DUE",
                should_retrain=True,
                trigger_reason="SCHEDULED",
                model_age_days=age_days,
                baseline_oos_auc=base_auc,
                baseline_oos_accuracy=base_acc,
                evaluated_predictions=n_eval,
                live_accuracy=live_acc,
                accuracy_drop=acc_drop,
                brier_score=brier,
                message=(
                    f"Jadwal retrain tiba untuk {sym}: umur model {age_days:.1f} hari "
                    f"(batas {self.retrain_interval_days} hari)."
                ),
            )

        if base_auc < 0.50:
            return DriftAssessment(
                symbol=sym,
                timeframe=timeframe,
                status="LOW_QUALITY",
                should_retrain=False,
                trigger_reason="LOW_AUC_GUARD",
                model_age_days=age_days,
                baseline_oos_auc=base_auc,
                baseline_oos_accuracy=base_acc,
                evaluated_predictions=n_eval,
                live_accuracy=live_acc,
                accuracy_drop=acc_drop,
                brier_score=brier,
                message=(
                    f"Kualitas model {sym} rendah (OOS AUC {base_auc:.3f} < 0.500): "
                    f"entry otomatis diblokir oleh Model Quality Gate."
                ),
            )

        return DriftAssessment(
            symbol=sym,
            timeframe=timeframe,
            status="HEALTHY",
            should_retrain=False,
            trigger_reason="NONE",
            model_age_days=age_days,
            baseline_oos_auc=base_auc,
            baseline_oos_accuracy=base_acc,
            evaluated_predictions=n_eval,
            live_accuracy=live_acc,
            accuracy_drop=acc_drop,
            brier_score=brier,
            message=f"Model {sym} sehat (OOS AUC {base_auc:.3f}, umur {age_days:.1f} hari).",
        )
