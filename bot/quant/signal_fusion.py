"""Bayesian log-odds signal fusion combining calibrated ML prior with causal market evidence."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any


@dataclass
class BayesianFusionResult:
    prior_prob: float
    posterior_prob: float
    total_log_odds_delta: float
    evidences: list[dict[str, Any]] = field(default_factory=list)
    enabled: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "prior_prob": round(self.prior_prob, 4),
            "posterior_prob": round(self.posterior_prob, 4),
            "prob_delta": round(self.posterior_prob - self.prior_prob, 4),
            "total_log_odds_delta": round(self.total_log_odds_delta, 4),
            "evidences": list(self.evidences),
        }


def _clip(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, float(val)))


def _prob_to_logit(p: float) -> float:
    cp = _clip(p, 0.02, 0.98)
    return math.log(cp / (1.0 - cp))


def _logit_to_prob(logit: float) -> float:
    clamped = _clip(logit, -8.0, 8.0)
    return 1.0 / (1.0 + math.exp(-clamped))


def bayesian_fuse_probability(
    prior_prob: float,
    derivatives: dict[str, Any] | None = None,
    orderbook: dict[str, Any] | None = None,
    sentiment_score: float | None = None,
    enabled: bool = True,
    max_total_delta: float = 0.85,
) -> BayesianFusionResult:
    """Update calibrated ML prior P(up) via bounded Bayesian log-odds likelihood ratios."""
    raw_p = 0.5 if prior_prob is None or not math.isfinite(float(prior_prob)) else float(prior_prob)
    prior = _clip(raw_p, 0.02, 0.98)

    if not enabled:
        return BayesianFusionResult(
            prior_prob=prior,
            posterior_prob=prior,
            total_log_odds_delta=0.0,
            evidences=[],
            enabled=False,
        )

    evidences: list[dict[str, Any]] = []
    raw_delta = 0.0

    # 1. Order Book Imbalance (OBI) evidence: [-0.35, +0.35]
    if orderbook and orderbook.get("obi") is not None:
        try:
            obi = float(orderbook["obi"])
            if math.isfinite(obi) and abs(obi) >= 0.05:
                delta_obi = _clip(obi * 0.35, -0.35, 0.35)
                raw_delta += delta_obi
                evidences.append(
                    {
                        "source": "ORDERBOOK_OBI",
                        "value": round(obi, 3),
                        "log_odds_delta": round(delta_obi, 4),
                        "direction": "BULLISH" if delta_obi > 0 else "BEARISH",
                        "note": f"Order book imbalance {obi:+.2f}",
                    }
                )
        except (TypeError, ValueError):
            pass

    # 2. Derivatives Funding Rate (contrarian at extremes, mild confirmation in healthy zone)
    if derivatives:
        fr_raw = derivatives.get("funding_rate")
        if fr_raw is None and derivatives.get("funding_rate_pct") is not None:
            fr_raw = float(derivatives["funding_rate_pct"]) / 100.0
        if fr_raw is not None:
            try:
                fr = float(fr_raw)
                if math.isfinite(fr):
                    delta_fr = 0.0
                    note = ""
                    if fr >= 0.0008:
                        # Overcrowded long funding -> contrarian bearish penalty
                        delta_fr = -_clip((fr - 0.0005) * 250.0, 0.05, 0.35)
                        note = f"Crowded long funding ({fr * 100:.3f}%) -> contrarian caution"
                    elif fr <= -0.0008:
                        # Overcrowded short funding -> short squeeze bullish boost
                        delta_fr = _clip((-fr - 0.0005) * 250.0, 0.05, 0.35)
                        note = f"Crowded short funding ({fr * 100:.3f}%) -> squeeze edge"
                    elif abs(fr) >= 0.0001:
                        delta_fr = _clip(fr * 160.0, -0.10, 0.10)
                        note = f"Healthy funding alignment ({fr * 100:+.3f}%)"

                    if abs(delta_fr) >= 0.01:
                        raw_delta += delta_fr
                        evidences.append(
                            {
                                "source": "FUNDING_RATE",
                                "value": round(fr * 100.0, 4),
                                "log_odds_delta": round(delta_fr, 4),
                                "direction": "BULLISH" if delta_fr > 0 else "BEARISH",
                                "note": note,
                            }
                        )
            except (TypeError, ValueError):
                pass

        # 3. Open Interest 24h change evidence
        oi_raw = derivatives.get("oi_change_24h")
        if oi_raw is None and derivatives.get("oi_change_24h_pct") is not None:
            oi_raw = float(derivatives["oi_change_24h_pct"]) / 100.0
        if oi_raw is not None:
            try:
                oi_chg = float(oi_raw)
                if math.isfinite(oi_chg) and abs(oi_chg) >= 0.03:
                    if oi_chg >= 0.18:
                        fr_fallback = (
                            float(derivatives["funding_rate_pct"]) / 100.0
                            if derivatives.get("funding_rate") is None and derivatives.get("funding_rate_pct") is not None
                            else float(derivatives.get("funding_rate") or 0.0)
                        )
                        delta_oi = -0.14 if fr_fallback >= 0 else 0.10
                        oi_note = f"OI surge +{oi_chg * 100:.1f}% (leverage crowding)"
                    else:
                        prior_dir = 1.0 if prior >= 0.5 else -1.0
                        delta_oi = _clip(oi_chg * 0.55, -0.12, 0.12) * prior_dir
                        oi_note = f"OI 24h {oi_chg * 100:+.1f}% confirmation"
                    if abs(delta_oi) >= 0.01:
                        raw_delta += delta_oi
                        evidences.append(
                            {
                                "source": "OPEN_INTEREST",
                                "value": round(oi_chg * 100.0, 2),
                                "log_odds_delta": round(delta_oi, 4),
                                "direction": "BULLISH" if delta_oi > 0 else "BEARISH",
                                "note": oi_note,
                            }
                        )
            except (TypeError, ValueError):
                pass

        # 4. Fear & Greed Index contrarian extremes
        fng_raw = derivatives.get("fear_greed_index")
        if fng_raw is None:
            fng_raw = derivatives.get("fear_greed_value")
        if fng_raw is not None:
            try:
                fng = float(fng_raw)
                if math.isfinite(fng):
                    delta_fng = 0.0
                    fng_note = ""
                    if fng >= 80.0:
                        delta_fng = -_clip((fng - 75.0) / 160.0, 0.03, 0.15)
                        fng_note = f"Extreme Greed ({fng:.0f}) contrarian caution"
                    elif fng <= 20.0:
                        delta_fng = _clip((25.0 - fng) / 160.0, 0.03, 0.15)
                        fng_note = f"Extreme Fear ({fng:.0f}) contrarian edge"
                    if abs(delta_fng) >= 0.01:
                        raw_delta += delta_fng
                        evidences.append(
                            {
                                "source": "FEAR_GREED",
                                "value": round(fng, 1),
                                "log_odds_delta": round(delta_fng, 4),
                                "direction": "BULLISH" if delta_fng > 0 else "BEARISH",
                                "note": fng_note,
                            }
                        )
            except (TypeError, ValueError):
                pass

    # 5. Optional AI sentiment score [-1, +1]
    if sentiment_score is not None:
        try:
            sent = float(sentiment_score)
            if math.isfinite(sent) and abs(sent) >= 0.10:
                delta_sent = _clip(sent * 0.25, -0.25, 0.25)
                raw_delta += delta_sent
                evidences.append(
                    {
                        "source": "AI_SENTIMENT",
                        "value": round(sent, 3),
                        "log_odds_delta": round(delta_sent, 4),
                        "direction": "BULLISH" if delta_sent > 0 else "BEARISH",
                        "note": f"AI sentiment score {sent:+.2f}",
                    }
                )
        except (TypeError, ValueError):
            pass

    bounded_delta = _clip(raw_delta, -abs(max_total_delta), abs(max_total_delta))
    posterior = _logit_to_prob(_prob_to_logit(prior) + bounded_delta)

    return BayesianFusionResult(
        prior_prob=prior,
        posterior_prob=posterior,
        total_log_odds_delta=bounded_delta,
        evidences=evidences,
        enabled=True,
    )
