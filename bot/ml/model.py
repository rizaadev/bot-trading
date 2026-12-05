"""Walk-forward LightGBM + XGBoost Ensemble classifier with purged CV and regime switching."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import logging
import os
from pathlib import Path
import re
import tempfile
import threading
from typing import Any

import joblib
import lightgbm as lgb
import numpy as np
import pandas as pd
import xgboost as xgb
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, brier_score_loss, precision_score, recall_score, roc_auc_score
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from bot.features.indicators import (
    ALL_FEATURE_COLUMNS,
    FEATURE_COLUMNS,
    WARMUP_BARS,
    build_feature_frame,
    summarize_latest_technicals,
)
from bot.ml.regime import blend_signal_with_regime

logger = logging.getLogger("octaviq.ml.model")

_SAFE_SLUG_RE = re.compile(r"[^A-Z0-9_-]+")
_SAFE_TF_RE = re.compile(r"^[A-Za-z0-9_-]{1,16}$")

# Calendar encodings, ultra-slow EMA regime proxies, redundant duplicates, and sparse/step-function
# derivatives (which are already fused causally via Bayesian Signal Fusion & Vetting) overfit ML trees.
_NOISY_MODEL_FEATURES: frozenset[str] = frozenset(
    {
        "sin_hour",
        "cos_hour",
        "sin_dow",
        "cos_dow",
        "close_vs_ema_200",
        "mtf_16x_ema_trend",
        "mtf_16x_dist",
        "macd_norm",
        "macd_signal_norm",
        "stoch_d",
        "funding_rate_bps",
        "oi_change_6",
        "oi_zscore_20",
        "fng_norm",
        "fng_change_24",
    }
)


def evaluate_model_quality(
    model_metrics: dict[str, Any] | None,
    min_oos_auc: float = 0.51,
    max_brier_score: float = 0.26,
    enabled: bool = True,
) -> dict[str, Any]:
    """Deterministic pre-trade Model Quality Gate checking OOS ROC-AUC and Brier calibration."""
    metrics = model_metrics if isinstance(model_metrics, dict) else {}
    has_auc = "oos_roc_auc" in metrics and metrics.get("oos_roc_auc") is not None
    oos_auc = float(metrics.get("oos_roc_auc", 0.5)) if has_auc else None
    has_brier = "oos_brier_score" in metrics and metrics.get("oos_brier_score") is not None
    oos_brier = float(metrics.get("oos_brier_score", 0.25)) if has_brier else None
    calibrated = bool(metrics.get("calibrated", False))

    if not enabled:
        return {
            "passed": True,
            "enabled": False,
            "oos_roc_auc": round(oos_auc, 4) if oos_auc is not None else None,
            "oos_brier_score": round(oos_brier, 4) if oos_brier is not None else None,
            "calibrated": calibrated,
            "min_oos_auc": round(float(min_oos_auc), 4),
            "max_brier_score": round(float(max_brier_score), 4),
            "reason": "Model Quality Gate dinonaktifkan.",
        }

    if not has_auc:
        return {
            "passed": True,
            "enabled": True,
            "oos_roc_auc": None,
            "oos_brier_score": round(oos_brier, 4) if oos_brier is not None else None,
            "calibrated": calibrated,
            "min_oos_auc": round(float(min_oos_auc), 4),
            "max_brier_score": round(float(max_brier_score), 4),
            "reason": "Metrik OOS belum tersedia (bypass).",
        }

    failures: list[str] = []
    if oos_auc is not None and (not np.isfinite(oos_auc) or oos_auc < float(min_oos_auc)):
        failures.append(f"OOS AUC {oos_auc:.3f} < batas {float(min_oos_auc):.3f}")
    if oos_brier is not None and (not np.isfinite(oos_brier) or oos_brier > float(max_brier_score)):
        failures.append(f"Brier {oos_brier:.3f} > batas {float(max_brier_score):.3f}")

    if failures:
        return {
            "passed": False,
            "enabled": True,
            "oos_roc_auc": round(oos_auc, 4) if oos_auc is not None else None,
            "oos_brier_score": round(oos_brier, 4) if oos_brier is not None else None,
            "calibrated": calibrated,
            "min_oos_auc": round(float(min_oos_auc), 4),
            "max_brier_score": round(float(max_brier_score), 4),
            "reason": f"Model Quality Gate menolak entry: {'; '.join(failures)}.",
        }

    brier_txt = f", Brier {oos_brier:.3f}" if oos_brier is not None else ""
    return {
        "passed": True,
        "enabled": True,
        "oos_roc_auc": round(oos_auc, 4) if oos_auc is not None else None,
        "oos_brier_score": round(oos_brier, 4) if oos_brier is not None else None,
        "calibrated": calibrated,
        "min_oos_auc": round(float(min_oos_auc), 4),
        "max_brier_score": round(float(max_brier_score), 4),
        "reason": f"Model lolos gate (OOS AUC {oos_auc:.3f}{brier_txt}).",
    }


@dataclass
class WalkForwardResult:
    """Outputs from purged walk-forward ensemble training and strict OOS inference."""

    symbol: str
    timeframe: str
    model: Any
    feature_columns: list[str]
    oos_probabilities: pd.Series
    featured_df: pd.DataFrame
    metrics: dict[str, Any]
    top_features: list[dict[str, Any]]
    model_path: Path | None = None


@dataclass
class MLSignalSnapshot:
    """Latest ensemble + regime-switched inference result for a symbol."""

    symbol: str
    timeframe: str
    prob_up: float  # final blended probability
    signal: str  # "BUY" | "SELL" | "HOLD"
    confidence: float
    price: float
    atr: float
    technicals: dict[str, float]
    model_metrics: dict[str, Any]
    lgbm_prob: float = 0.5
    xgb_prob: float = 0.5
    ensemble_prob: float = 0.5
    regime: str = "SIDEWAYS"
    active_strategy: str = "TREND_FOLLOWING"
    sub_strategy_score: float = 0.5
    regime_size_factor: float = 1.0
    bar_timestamp: int = 0
    meta_confidence: float = 0.5
    calibrated: bool = False
    effective_buy_threshold: float = 0.56
    effective_sell_threshold: float = 0.42


class ConstantProbModel:
    """Fallback constant-probability classifier when a fold has a single label class."""

    def __init__(self, prob_pos: float, n_features: int = len(FEATURE_COLUMNS)) -> None:
        self.prob_pos = float(np.clip(prob_pos, 0.01, 0.99))
        self.feature_importances_ = np.zeros(n_features, dtype=float)

    def predict_proba(self, x: pd.DataFrame | np.ndarray) -> np.ndarray:
        n = len(x)
        p1 = np.full(n, self.prob_pos, dtype=float)
        return np.column_stack([1.0 - p1, p1])

    def predict_components(self, x: pd.DataFrame | np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        p1 = np.full(len(x), self.prob_pos, dtype=float)
        return p1, p1, p1


class EnsembleSignalClassifier:
    """Blended LightGBM + XGBoost + L2 Linear binary probability classifier."""

    def __init__(
        self,
        lgbm_model: Any,
        xgb_model: Any | None = None,
        lgbm_weight: float = 0.55,
        linear_model: Any | None = None,
        linear_weight: float = 0.30,
        selected_features: list[str] | None = None,
        all_features: list[str] | None = None,
    ) -> None:
        self.lgbm_model = lgbm_model
        self.xgb_model = xgb_model
        self.linear_model = linear_model
        self.lgbm_weight = float(np.clip(lgbm_weight, 0.0, 1.0)) if xgb_model is not None else 1.0
        self.linear_weight = float(np.clip(linear_weight, 0.0, 0.6)) if linear_model is not None else 0.0
        self.selected_features = list(selected_features) if selected_features else None
        self.all_features = list(all_features) if all_features else None

        lgb_imp = np.asarray(getattr(lgbm_model, "feature_importances_", []), dtype=float)
        if lgb_imp.sum() > 0:
            lgb_imp = lgb_imp / lgb_imp.sum()

        if xgb_model is not None:
            xgb_imp = np.asarray(getattr(xgb_model, "feature_importances_", []), dtype=float)
            if xgb_imp.sum() > 0:
                xgb_imp = xgb_imp / xgb_imp.sum()
            if len(xgb_imp) == len(lgb_imp):
                gbdt_imp = self.lgbm_weight * lgb_imp + (1.0 - self.lgbm_weight) * xgb_imp
            else:
                gbdt_imp = lgb_imp
        else:
            gbdt_imp = lgb_imp

        sub_imp = gbdt_imp
        if linear_model is not None and self.linear_weight > 0.0:
            lr_step = linear_model.named_steps.get("lr") if hasattr(linear_model, "named_steps") else linear_model
            coef = np.abs(np.asarray(getattr(lr_step, "coef_", []), dtype=float)).ravel()
            if coef.sum() > 0 and len(coef) == len(gbdt_imp):
                coef = coef / coef.sum()
                sub_imp = (1.0 - self.linear_weight) * gbdt_imp + self.linear_weight * coef

        if self.all_features and self.selected_features and len(sub_imp) == len(self.selected_features):
            idx_map = {col: idx for idx, col in enumerate(self.all_features)}
            full_imp = np.zeros(len(self.all_features), dtype=float)
            for col, imp_val in zip(self.selected_features, sub_imp):
                pos = idx_map.get(col)
                if pos is not None:
                    full_imp[pos] = imp_val
            self.feature_importances_ = full_imp
        else:
            self.feature_importances_ = sub_imp

    def _slice_features(self, x: pd.DataFrame) -> pd.DataFrame:
        if self.selected_features and isinstance(x, pd.DataFrame):
            return x[self.selected_features]
        return x

    def predict_components(self, x: pd.DataFrame) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Return (ensemble_p1, lgbm_p1, xgb_p1) probability arrays."""
        x_in = self._slice_features(x)
        p_lgb = self.lgbm_model.predict_proba(x_in)[:, 1]
        if self.xgb_model is None:
            p_xgb = p_lgb
            p_gbdt = p_lgb
        else:
            p_xgb = self.xgb_model.predict_proba(x_in)[:, 1]
            p_gbdt = self.lgbm_weight * p_lgb + (1.0 - self.lgbm_weight) * p_xgb

        if self.linear_model is not None and self.linear_weight > 0.0:
            p_lin = self.linear_model.predict_proba(x_in)[:, 1]
            p_ens = (1.0 - self.linear_weight) * p_gbdt + self.linear_weight * p_lin
        else:
            p_ens = p_gbdt
        return np.clip(p_ens, 0.01, 0.99), np.clip(p_lgb, 0.01, 0.99), np.clip(p_xgb, 0.01, 0.99)

    def predict_proba(self, x: pd.DataFrame) -> np.ndarray:
        p_ens, _, _ = self.predict_components(x)
        return np.column_stack([1.0 - p_ens, p_ens])


def _logit_clip(probs: np.ndarray) -> np.ndarray:
    clipped = np.clip(np.asarray(probs, dtype=float), 1e-4, 1.0 - 1e-4)
    return np.log(clipped / (1.0 - clipped)).reshape(-1, 1)


class CalibratedEnsembleClassifier:
    """Wraps EnsembleSignalClassifier with an out-of-fold Platt (Logistic) probability calibrator."""

    def __init__(self, base_model: Any, calibrator: LogisticRegression | None = None) -> None:
        self.base_model = base_model
        self.calibrator = calibrator
        self.calibrated = calibrator is not None
        self.feature_importances_ = np.asarray(
            getattr(base_model, "feature_importances_", []), dtype=float
        )

    def predict_components(self, x: pd.DataFrame) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        p_ens, p_lgb, p_xgb = self.base_model.predict_components(x)
        if self.calibrator is None:
            return p_ens, p_lgb, p_xgb
        logits = _logit_clip(p_ens)
        p_cal = np.clip(self.calibrator.predict_proba(logits)[:, 1], 0.01, 0.99)
        return p_cal, p_lgb, p_xgb

    def predict_proba(self, x: pd.DataFrame) -> np.ndarray:
        p_cal, _, _ = self.predict_components(x)
        return np.column_stack([1.0 - p_cal, p_cal])


def safe_symbol_slug(symbol: str) -> str:
    cleaned = str(symbol or "").strip().upper().replace("/", "_").replace(":", "_")
    cleaned = _SAFE_SLUG_RE.sub("_", cleaned).strip("._-")
    if not cleaned:
        raise ValueError("Invalid symbol for model path")
    return cleaned


def _safe_timeframe(timeframe: str) -> str:
    tf = str(timeframe or "").strip()
    if not _SAFE_TF_RE.fullmatch(tf) or ".." in tf:
        raise ValueError(f"Invalid timeframe for model path: {timeframe!r}")
    return tf


def create_forward_labels(
    featured_df: pd.DataFrame, horizon_bars: int = 4, target_return_pct: float = 0.006
) -> pd.Series:
    """Label bar t as 1 if close[t + horizon] / close[t] - 1 > target_return_pct else 0."""
    fwd_ret = featured_df["close"].shift(-horizon_bars) / featured_df["close"] - 1.0
    labels = pd.Series(np.nan, index=featured_df.index, dtype=float)
    valid = fwd_ret.notna()
    labels.loc[valid] = (fwd_ret.loc[valid] > target_return_pct).astype(float)
    return labels


def create_triple_barrier_labels(
    featured_df: pd.DataFrame,
    max_holding_bars: int = 12,
    tp_atr_mult: float = 2.0,
    sl_atr_mult: float = 1.5,
    min_expiry_return: float = 0.004,
) -> pd.Series:
    """Triple-Barrier labeling: 1 if TP barrier hits before SL barrier (conservative tie-break)."""
    n = len(featured_df)
    labels = pd.Series(np.nan, index=featured_df.index, dtype=float)
    if n <= max_holding_bars:
        return labels

    closes = featured_df["close"].to_numpy(dtype=float)
    highs = featured_df["high"].to_numpy(dtype=float)
    lows = featured_df["low"].to_numpy(dtype=float)
    atrs = (
        featured_df["atr_14"].to_numpy(dtype=float)
        if "atr_14" in featured_df.columns
        else np.full(n, np.nan, dtype=float)
    )

    horizon = int(max(1, max_holding_bars))
    for t in range(n - horizon):
        entry = closes[t]
        if not np.isfinite(entry) or entry <= 0.0:
            continue
        raw_atr = atrs[t] if np.isfinite(atrs[t]) and atrs[t] > 0.0 else entry * 0.01
        atr = max(raw_atr, entry * 0.004)
        upper = entry + tp_atr_mult * atr
        lower = entry - sl_atr_mult * atr

        decided = False
        for k in range(1, horizon + 1):
            idx = t + k
            # Conservative tie-break: stop-loss barrier checked BEFORE take-profit
            if lows[idx] <= lower:
                labels.iat[t] = 0.0
                decided = True
                break
            if highs[idx] >= upper:
                labels.iat[t] = 1.0
                decided = True
                break

        if not decided:
            end_ret = (closes[t + horizon] / entry) - 1.0
            labels.iat[t] = 1.0 if end_ret > min_expiry_return else 0.0

    return labels


def purged_walk_forward_splits(
    n_samples: int,
    n_splits: int = 5,
    embargo_bars: int = 4,
    min_train_ratio: float = 0.40,
) -> list[tuple[np.ndarray, np.ndarray]]:
    """Expanding-window chronological splits with a strict purge/embargo gap."""
    if n_samples < 120:
        raise ValueError(f"Insufficient samples for walk-forward validation: {n_samples}")

    first_test_start = max(int(n_samples * min_train_ratio), embargo_bars + 40)
    remaining = n_samples - first_test_start
    fold_size = max(remaining // n_splits, 15)

    splits: list[tuple[np.ndarray, np.ndarray]] = []
    for i in range(n_splits):
        test_start = first_test_start + i * fold_size
        if test_start >= n_samples:
            break
        test_end = n_samples if i == n_splits - 1 else min(test_start + fold_size, n_samples)
        train_end = test_start - embargo_bars
        if train_end < 30 or test_end <= test_start:
            continue
        train_idx = np.arange(0, train_end, dtype=int)
        test_idx = np.arange(test_start, test_end, dtype=int)
        splits.append((train_idx, test_idx))

    if not splits:
        raise ValueError("Unable to construct valid purged walk-forward splits.")
    return splits


def _compute_time_decay_weights(n_samples: int, decay_per_720: float = 0.85) -> np.ndarray | None:
    """Gentle exponential recency weights so long histories stay adaptive to current regimes."""
    if n_samples < 200 or decay_per_720 >= 1.0:
        return None
    ages = np.arange(n_samples - 1, -1, -1, dtype=float)
    weights = np.power(float(decay_per_720), ages / 720.0)
    mean_w = float(weights.mean())
    return (weights / mean_w) if mean_w > 0.0 else None


def _build_lgbm(n_samples: int = 500, random_state: int = 42) -> lgb.LGBMClassifier:
    min_leaf = int(max(20, min(60, n_samples // 30)))
    return lgb.LGBMClassifier(
        objective="binary",
        n_estimators=100,
        learning_rate=0.025,
        num_leaves=7,
        max_depth=3,
        min_child_samples=min_leaf,
        subsample=0.75,
        subsample_freq=1,
        colsample_bytree=0.65,
        reg_alpha=1.5,
        reg_lambda=4.0,
        random_state=random_state,
        verbosity=-1,
        n_jobs=1,
    )


def _build_xgb(n_samples: int = 500, random_state: int = 42) -> xgb.XGBClassifier:
    min_child = float(max(10, min(40, n_samples // 40)))
    return xgb.XGBClassifier(
        objective="binary:logistic",
        n_estimators=100,
        learning_rate=0.025,
        max_depth=3,
        min_child_weight=min_child,
        subsample=0.75,
        colsample_bytree=0.65,
        reg_alpha=1.5,
        reg_lambda=4.0,
        eval_metric="logloss",
        random_state=random_state,
        verbosity=0,
        n_jobs=1,
    )


def _build_linear(random_state: int = 42) -> Pipeline:
    return Pipeline(
        [
            ("scaler", StandardScaler()),
            ("lr", LogisticRegression(C=0.05, max_iter=300, random_state=random_state)),
        ]
    )


def _fit_ensemble(
    x_train: pd.DataFrame,
    y_train: np.ndarray,
    enable_xgb: bool = True,
    lgbm_weight: float = 0.55,
    enable_calibration: bool = False,
    embargo_bars: int = 4,
) -> Any:
    unique = np.unique(y_train)
    if len(unique) < 2:
        return ConstantProbModel(float(unique[0]), n_features=x_train.shape[1])

    all_cols = list(x_train.columns)
    selected_cols = [c for c in all_cols if c not in _NOISY_MODEL_FEATURES]
    if not selected_cols:
        selected_cols = all_cols

    def _fit_base(xb: pd.DataFrame, yb: np.ndarray) -> Any:
        u = np.unique(yb)
        if len(u) < 2:
            return ConstantProbModel(float(u[0]), n_features=xb.shape[1])
        x_sel = xb[selected_cols]
        sw = _compute_time_decay_weights(len(yb))
        lgbm_clf = _build_lgbm(n_samples=len(yb))
        lgbm_clf.fit(x_sel, yb, sample_weight=sw)
        xgb_clf = None
        if enable_xgb:
            xgb_clf = _build_xgb(n_samples=len(yb))
            xgb_clf.fit(x_sel, yb, sample_weight=sw)
        linear_clf = None
        try:
            linear_clf = _build_linear()
            if sw is not None:
                linear_clf.fit(x_sel, yb, lr__sample_weight=sw)
            else:
                linear_clf.fit(x_sel, yb)
        except Exception as exc:  # noqa: BLE001
            logger.debug("Linear ensemble component skipped: %s", exc)
            linear_clf = None
        return EnsembleSignalClassifier(
            lgbm_model=lgbm_clf,
            xgb_model=xgb_clf,
            lgbm_weight=lgbm_weight,
            linear_model=linear_clf,
            linear_weight=0.30 if linear_clf is not None else 0.0,
            selected_features=selected_cols,
            all_features=all_cols,
        )

    calibrator: LogisticRegression | None = None
    n = len(x_train)
    if enable_calibration and n >= 100:
        cal_start = int(n * 0.80)
        purge = max(1, int(embargo_bars))
        fit_end = cal_start - purge
        if fit_end >= 30 and (n - cal_start) >= 20:
            y_sub = y_train[:fit_end]
            y_cal = y_train[cal_start:]
            if len(np.unique(y_sub)) == 2 and len(np.unique(y_cal)) == 2:
                try:
                    sub_base = _fit_base(x_train.iloc[:fit_end], y_sub)
                    p_val, _, _ = sub_base.predict_components(x_train.iloc[cal_start:])
                    logits = _logit_clip(p_val)
                    lr = LogisticRegression(C=0.5, max_iter=300)
                    lr.fit(logits, y_cal)
                    if np.isfinite(lr.coef_).all() and float(lr.coef_[0, 0]) > 0.0:
                        p_cal_val = np.clip(lr.predict_proba(logits)[:, 1], 0.01, 0.99)
                        brier_raw = float(brier_score_loss(y_cal, np.clip(p_val, 0.01, 0.99)))
                        brier_cal = float(brier_score_loss(y_cal, p_cal_val))
                        if brier_cal <= brier_raw + 0.005:
                            calibrator = lr
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Probability calibrator fit failed; using uncalibrated base ensemble: %s", exc)
                    calibrator = None

    final_base = _fit_base(x_train, y_train)
    if calibrator is not None:
        return CalibratedEnsembleClassifier(base_model=final_base, calibrator=calibrator)
    return final_base


class SignalModelManager:
    """Trains, persists, loads, and runs walk-forward LightGBM + XGBoost ensemble models."""

    def __init__(
        self,
        models_dir: Path | str,
        horizon_bars: int = 4,
        target_return_pct: float = 0.006,
        buy_prob_threshold: float = 0.56,
        sell_prob_threshold: float = 0.42,
        enable_ensemble_xgb: bool = True,
        lgbm_weight: float = 0.55,
        enable_regime_switching: bool = True,
        labeling_mode: str = "triple_barrier",
        enable_alpha_features: bool = True,
        enable_prob_calibration: bool = True,
        tp_atr_mult: float = 2.0,
        sl_atr_mult: float = 1.5,
    ) -> None:
        self.models_dir = Path(models_dir)
        self.models_dir.mkdir(parents=True, exist_ok=True)
        self.horizon_bars = int(horizon_bars)
        self.target_return_pct = float(target_return_pct)
        self.buy_prob_threshold = float(buy_prob_threshold)
        self.sell_prob_threshold = float(sell_prob_threshold)
        self.enable_ensemble_xgb = bool(enable_ensemble_xgb)
        self.lgbm_weight = float(lgbm_weight)
        self.enable_regime_switching = bool(enable_regime_switching)
        clean_mode = (labeling_mode or "triple_barrier").strip().lower()
        self.labeling_mode = clean_mode if clean_mode in ("triple_barrier", "forward_return") else "triple_barrier"
        self.enable_alpha_features = bool(enable_alpha_features)
        self.enable_prob_calibration = bool(enable_prob_calibration)
        self.tp_atr_mult = float(tp_atr_mult)
        self.sl_atr_mult = float(sl_atr_mult)
        self._lock = threading.RLock()
        self._cache: dict[tuple[str, str], dict[str, Any]] = {}

    def model_path(self, symbol: str, timeframe: str) -> Path:
        base_dir = self.models_dir.resolve()
        candidate = (base_dir / f"{safe_symbol_slug(symbol)}_{_safe_timeframe(timeframe)}.joblib").resolve()
        if candidate.parent != base_dir:
            raise ValueError("Unsafe model path traversal detected")
        return candidate

    def train_walk_forward(
        self,
        symbol: str,
        timeframe: str,
        ohlcv_df: pd.DataFrame,
        n_splits: int = 5,
        save: bool = True,
        btc_df: pd.DataFrame | None = None,
    ) -> WalkForwardResult:
        """Train LightGBM + XGBoost ensemble with purged walk-forward CV and strict OOS probs."""
        featured = build_feature_frame(ohlcv_df, btc_df=btc_df)
        active_features = list(ALL_FEATURE_COLUMNS if self.enable_alpha_features else FEATURE_COLUMNS)

        if self.labeling_mode == "triple_barrier":
            max_hold = max(self.horizon_bars * 3, 12)
            labels = create_triple_barrier_labels(
                featured,
                max_holding_bars=max_hold,
                tp_atr_mult=self.tp_atr_mult,
                sl_atr_mult=self.sl_atr_mult,
                min_expiry_return=max(0.002, self.target_return_pct * 0.65),
            )
            raw_embargo = max_hold
        else:
            labels = create_forward_labels(
                featured,
                horizon_bars=self.horizon_bars,
                target_return_pct=self.target_return_pct,
            )
            raw_embargo = self.horizon_bars

        valid_mask = (
            (featured.index >= WARMUP_BARS)
            & featured[active_features].notna().all(axis=1)
            & labels.notna()
        )
        valid_indices = featured.index[valid_mask].to_numpy()
        if len(valid_indices) < 120:
            raise ValueError(
                f"Data terlalu sedikit untuk training ({len(valid_indices)} bar valid; minimal 120)."
            )

        x_all = featured.loc[valid_indices, active_features].reset_index(drop=True)
        y_all = labels.loc[valid_indices].astype(int).to_numpy()

        embargo = max(int(raw_embargo), 4)
        splits = purged_walk_forward_splits(
            len(x_all), n_splits=n_splits, embargo_bars=embargo
        )

        oos_ens_local = np.full(len(x_all), np.nan, dtype=float)
        oos_lgb_local = np.full(len(x_all), np.nan, dtype=float)
        oos_xgb_local = np.full(len(x_all), np.nan, dtype=float)
        fold_metrics: list[dict[str, Any]] = []

        for fold_idx, (tr_idx, te_idx) in enumerate(splits, start=1):
            clf = _fit_ensemble(
                x_all.iloc[tr_idx],
                y_all[tr_idx],
                enable_xgb=self.enable_ensemble_xgb,
                lgbm_weight=self.lgbm_weight,
                enable_calibration=self.enable_prob_calibration,
                embargo_bars=embargo,
            )
            p_ens, p_lgb, p_xgb = clf.predict_components(x_all.iloc[te_idx])
            oos_ens_local[te_idx] = p_ens
            oos_lgb_local[te_idx] = p_lgb
            oos_xgb_local[te_idx] = p_xgb

            y_true = y_all[te_idx]
            y_pred = (p_ens >= 0.5).astype(int)
            has_both = len(np.unique(y_true)) == 2
            fold_metrics.append(
                {
                    "fold": fold_idx,
                    "train_samples": int(len(tr_idx)),
                    "test_samples": int(len(te_idx)),
                    "accuracy": round(float(accuracy_score(y_true, y_pred)), 4),
                    "roc_auc": round(float(roc_auc_score(y_true, p_ens)) if has_both else 0.5, 4),
                    "lgbm_auc": round(float(roc_auc_score(y_true, p_lgb)) if has_both else 0.5, 4),
                    "xgb_auc": round(float(roc_auc_score(y_true, p_xgb)) if has_both else 0.5, 4),
                }
            )

        oos_mask = ~np.isnan(oos_ens_local)
        y_oos_true = y_all[oos_mask]
        p_oos = oos_ens_local[oos_mask]
        p_lgb_oos = oos_lgb_local[oos_mask]
        p_xgb_oos = oos_xgb_local[oos_mask]
        y_oos_pred = (p_oos >= self.buy_prob_threshold).astype(int)
        y_oos_pred_50 = (p_oos >= 0.5).astype(int)

        has_both = len(np.unique(y_oos_true)) == 2
        overall_auc = float(roc_auc_score(y_oos_true, p_oos)) if has_both else 0.5
        lgb_auc = float(roc_auc_score(y_oos_true, p_lgb_oos)) if has_both else 0.5
        xgb_auc = float(roc_auc_score(y_oos_true, p_xgb_oos)) if has_both else 0.5
        brier = float(brier_score_loss(y_oos_true, np.clip(p_oos, 0.0, 1.0))) if len(y_oos_true) > 0 else 0.25
        oos_pos_rate = float(y_oos_true.mean()) if len(y_oos_true) > 0 else 0.5
        brier_baseline = float(oos_pos_rate * (1.0 - oos_pos_rate))
        brier_skill = float(1.0 - (brier / max(brier_baseline, 1e-6))) if brier_baseline > 0.0 else 0.0
        fold_aucs = [float(f["roc_auc"]) for f in fold_metrics]
        fold_auc_mean = float(np.mean(fold_aucs)) if fold_aucs else 0.5
        fold_auc_std = float(np.std(fold_aucs)) if fold_aucs else 0.0

        final_model = _fit_ensemble(
            x_all,
            y_all,
            enable_xgb=self.enable_ensemble_xgb,
            lgbm_weight=self.lgbm_weight,
            enable_calibration=self.enable_prob_calibration,
            embargo_bars=embargo,
        )
        is_calibrated = bool(getattr(final_model, "calibrated", False))
        base_inner = getattr(final_model, "base_model", final_model)
        active_model_features = len(getattr(base_inner, "selected_features", None) or active_features)

        metrics: dict[str, Any] = {
            "symbol": symbol.upper(),
            "timeframe": timeframe,
            "model_type": "LightGBM+XGBoost Ensemble" if self.enable_ensemble_xgb else "LightGBM",
            "labeling_mode": self.labeling_mode,
            "calibrated": is_calibrated,
            "feature_count": len(active_features),
            "active_model_features": active_model_features,
            "trained_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
            "total_bars": int(len(featured)),
            "usable_samples": int(len(x_all)),
            "oos_samples": int(oos_mask.sum()),
            "positive_rate": round(float(y_all.mean()), 4),
            "oos_accuracy": round(float(accuracy_score(y_oos_true, y_oos_pred_50)), 4),
            "oos_roc_auc": round(overall_auc, 4),
            "oos_brier_score": round(brier, 4),
            "oos_brier_baseline": round(brier_baseline, 4),
            "oos_brier_skill": round(brier_skill, 4),
            "fold_auc_mean": round(fold_auc_mean, 4),
            "fold_auc_std": round(fold_auc_std, 4),
            "lgbm_oos_roc_auc": round(lgb_auc, 4),
            "xgb_oos_roc_auc": round(xgb_auc, 4),
            "oos_buy_precision": round(
                float(precision_score(y_oos_true, y_oos_pred, zero_division=0)), 4
            ),
            "oos_buy_recall": round(
                float(recall_score(y_oos_true, y_oos_pred, zero_division=0)), 4
            ),
            "horizon_bars": self.horizon_bars,
            "target_return_pct": self.target_return_pct,
            "buy_prob_threshold": self.buy_prob_threshold,
            "fold_metrics": fold_metrics,
        }
        q_check = evaluate_model_quality(metrics)
        metrics["model_quality_ok"] = bool(q_check["passed"])
        metrics["model_quality_reason"] = str(q_check["reason"])

        importances = np.asarray(
            getattr(final_model, "feature_importances_", np.zeros(len(active_features))),
            dtype=float,
        )
        total_imp = float(importances.sum()) or 1.0
        top_features = sorted(
            [
                {"feature": feat, "importance": round(float(imp / total_imp), 4)}
                for feat, imp in zip(active_features, importances)
            ],
            key=lambda item: item["importance"],
            reverse=True,
        )[:12]

        oos_series = pd.Series(np.nan, index=featured.index, dtype=float)
        oos_series.loc[valid_indices[oos_mask]] = p_oos

        saved_path: Path | None = None
        if save:
            saved_path = self.model_path(symbol, timeframe)
            bundle = {
                "model": final_model,
                "feature_columns": active_features,
                "metrics": metrics,
                "top_features": top_features,
            }
            with self._lock:
                self.models_dir.mkdir(parents=True, exist_ok=True)
                fd, tmp_name = tempfile.mkstemp(
                    dir=str(self.models_dir),
                    prefix=f".{saved_path.stem}_",
                    suffix=".tmp",
                )
                os.close(fd)
                tmp_path = Path(tmp_name)
                try:
                    joblib.dump(bundle, tmp_path)
                    os.replace(str(tmp_path), str(saved_path))
                finally:
                    if tmp_path.exists():
                        tmp_path.unlink(missing_ok=True)
                self._cache[(symbol.upper(), timeframe)] = bundle

        return WalkForwardResult(
            symbol=symbol.upper(),
            timeframe=timeframe,
            model=final_model,
            feature_columns=active_features,
            oos_probabilities=oos_series,
            featured_df=featured,
            metrics=metrics,
            top_features=top_features,
            model_path=saved_path,
        )

    def load_bundle(self, symbol: str, timeframe: str) -> dict[str, Any] | None:
        key = (symbol.upper(), _safe_timeframe(timeframe))
        with self._lock:
            if key in self._cache:
                return self._cache[key]
            path = self.model_path(symbol, timeframe)
            if not path.exists():
                return None
            bundle = joblib.load(path)
            self._cache[key] = bundle
            return bundle

    def list_saved_models(self) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        with self._lock:
            paths = sorted(self.models_dir.glob("*.joblib"))
        for path in paths:
            try:
                bundle = joblib.load(path)
                results.append(
                    {
                        "file": path.name,
                        "metrics": bundle.get("metrics", {}),
                        "top_features": bundle.get("top_features", []),
                    }
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("Skipping corrupt/unreadable model bundle %s: %s", path.name, exc)
                continue
        return results

    def predict_latest(
        self,
        symbol: str,
        timeframe: str,
        ohlcv_df: pd.DataFrame,
        auto_train: bool = True,
        btc_df: pd.DataFrame | None = None,
    ) -> MLSignalSnapshot:
        """Generate ensemble probability, regime-adapted signal, and component diagnostics."""
        symbol = symbol.upper()
        bundle = self.load_bundle(symbol, timeframe)
        if bundle is None:
            if not auto_train:
                raise FileNotFoundError(f"Model belum dilatih untuk {symbol} ({timeframe}).")
            wf = self.train_walk_forward(symbol, timeframe, ohlcv_df, save=True, btc_df=btc_df)
            bundle = {
                "model": wf.model,
                "feature_columns": wf.feature_columns,
                "metrics": wf.metrics,
                "top_features": wf.top_features,
            }
            featured = wf.featured_df
        else:
            featured = build_feature_frame(ohlcv_df, btc_df=btc_df)

        feat_cols = bundle["feature_columns"]
        valid_rows = featured.dropna(subset=feat_cols)
        if valid_rows.empty:
            raise ValueError(f"Fitur teknikal belum cukup untuk inferensi {symbol}.")

        latest_df = valid_rows.iloc[[-1]]
        model = bundle["model"]
        if hasattr(model, "predict_components"):
            p_ens_arr, p_lgb_arr, p_xgb_arr = model.predict_components(latest_df[feat_cols])
            ensemble_prob = float(p_ens_arr[0])
            lgbm_prob = float(p_lgb_arr[0])
            xgb_prob = float(p_xgb_arr[0])
        else:
            ensemble_prob = float(model.predict_proba(latest_df[feat_cols])[0, 1])
            lgbm_prob = ensemble_prob
            xgb_prob = ensemble_prob

        latest_series = valid_rows.iloc[-1].to_dict()
        regime_dec = blend_signal_with_regime(
            ml_prob=ensemble_prob,
            row=latest_series,
            base_buy_threshold=self.buy_prob_threshold,
            base_sell_threshold=self.sell_prob_threshold,
            enable_regime_switching=self.enable_regime_switching,
        )

        confidence = round(min(1.0, abs(regime_dec.blended_prob - 0.5) * 2.0), 4)
        eff_ratio = float(latest_series.get("efficiency_ratio_14", 0.5))
        meta_confidence = round(
            min(1.0, max(0.45, 0.5 + abs(regime_dec.blended_prob - 0.5) * 1.4 + (eff_ratio - 0.3) * 0.4)),
            4,
        )
        technicals = summarize_latest_technicals(valid_rows)
        return MLSignalSnapshot(
            symbol=symbol,
            timeframe=timeframe,
            prob_up=regime_dec.blended_prob,
            signal=regime_dec.signal,
            confidence=confidence,
            price=float(latest_df["close"].iloc[0]),
            atr=float(latest_df["atr_14"].iloc[0]),
            technicals=technicals,
            model_metrics=bundle.get("metrics", {}),
            lgbm_prob=round(lgbm_prob, 4),
            xgb_prob=round(xgb_prob, 4),
            ensemble_prob=round(ensemble_prob, 4),
            regime=regime_dec.regime,
            active_strategy=regime_dec.active_strategy,
            sub_strategy_score=regime_dec.sub_strategy_score,
            regime_size_factor=regime_dec.regime_size_factor,
            bar_timestamp=int(latest_df["timestamp"].iloc[0]),
            meta_confidence=meta_confidence,
            calibrated=bool(getattr(model, "calibrated", bundle.get("metrics", {}).get("calibrated", False))),
            effective_buy_threshold=float(regime_dec.effective_buy_threshold),
            effective_sell_threshold=float(regime_dec.effective_sell_threshold),
        )
