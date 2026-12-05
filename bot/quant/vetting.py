"""Pre-trade microstructure vetting & per-symbol anti-whipsaw cooldown guardrails."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any


@dataclass
class VettingThresholds:
    enabled: bool = True
    max_spread_pct: float = 0.0035  # 0.35%
    min_orderbook_depth_usd: float = 25_000.0
    min_obi_for_long: float = -0.60
    max_obi_for_short: float = 0.60
    max_abs_funding_rate: float = 0.0015  # 0.15% per 8h
    max_oi_spike_pct: float = 0.35  # +35% 24h OI blowoff
    whipsaw_sl_limit: int = 2
    whipsaw_cooldown_minutes: int = 90


@dataclass
class VettingResult:
    passed: bool
    checks: list[dict[str, Any]] = field(default_factory=list)
    failed_reasons: list[str] = field(default_factory=list)
    spread_pct: float = 0.0
    bid_depth_usd: float = 0.0
    ask_depth_usd: float = 0.0
    obi: float = 0.0
    summary: str = "OK"

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "checks": list(self.checks),
            "failed_reasons": list(self.failed_reasons),
            "spread_pct": round(self.spread_pct * 100.0, 4),
            "bid_depth_usd": round(self.bid_depth_usd, 2),
            "ask_depth_usd": round(self.ask_depth_usd, 2),
            "obi": round(self.obi, 3),
            "summary": self.summary,
        }


def _parse_iso_utc(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(str(raw).strip())
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def evaluate_pre_trade_vetting(
    symbol: str,
    side: str,
    orderbook: dict[str, Any] | None = None,
    derivatives: dict[str, Any] | None = None,
    recent_symbol_trades: list[dict[str, Any]] | None = None,
    thresholds: VettingThresholds | None = None,
    now_utc: datetime | None = None,
) -> VettingResult:
    """Run deterministic microstructure, funding/OI crowding, and anti-whipsaw checks."""
    thr = thresholds or VettingThresholds()
    clean_side = "SHORT" if str(side).upper() == "SHORT" else "LONG"
    now = now_utc or datetime.now(timezone.utc)

    spread_pct = float((orderbook or {}).get("spread_pct") or 0.0)
    bid_depth = float((orderbook or {}).get("bid_depth_usd") or 0.0)
    ask_depth = float((orderbook or {}).get("ask_depth_usd") or 0.0)
    obi = float((orderbook or {}).get("obi") or 0.0)

    if not thr.enabled:
        return VettingResult(
            passed=True,
            checks=[],
            failed_reasons=[],
            spread_pct=spread_pct,
            bid_depth_usd=bid_depth,
            ask_depth_usd=ask_depth,
            obi=obi,
            summary="Pre-trade vetting nonaktif.",
        )

    checks: list[dict[str, Any]] = []
    failed: list[str] = []

    # 1. Live Order Book Availability & Spread Guard
    if orderbook:
        ob_source = str(orderbook.get("source") or "").upper()
        if ob_source == "SYNTHETIC_FALLBACK":
            checks.append(
                {
                    "name": "LIVE_ORDERBOOK",
                    "passed": False,
                    "value": ob_source,
                    "threshold": "LIVE L2 REQUIRED",
                }
            )
            failed.append(
                f"Order book live {symbol} gagal diambil (fallback sintetis) — entry ditahan demi keamanan likuiditas."
            )

        spread_ok = spread_pct <= thr.max_spread_pct
        checks.append(
            {
                "name": "SPREAD_GUARD",
                "passed": spread_ok,
                "value": f"{spread_pct * 100:.3f}%",
                "threshold": f"<= {thr.max_spread_pct * 100:.2f}%",
            }
        )
        if not spread_ok:
            failed.append(
                f"Spread {symbol} terlalu lebar ({spread_pct * 100:.3f}% > {thr.max_spread_pct * 100:.2f}%)."
            )

        # 2. Order Book Depth Guard (check side being crossed: ask depth for LONG, bid depth for SHORT)
        relevant_depth = ask_depth if clean_side == "LONG" else bid_depth
        min_side_depth = min(bid_depth, ask_depth)
        depth_ok = relevant_depth >= thr.min_orderbook_depth_usd and min_side_depth >= (
            thr.min_orderbook_depth_usd * 0.5
        )
        checks.append(
            {
                "name": "ORDERBOOK_DEPTH",
                "passed": depth_ok,
                "value": f"${relevant_depth:,.0f}",
                "threshold": f">= ${thr.min_orderbook_depth_usd:,.0f}",
            }
        )
        if not depth_ok:
            failed.append(
                f"Likuiditas order book {symbol} tipis (${relevant_depth:,.0f} < ${thr.min_orderbook_depth_usd:,.0f})."
            )

        # 3. Order Book Imbalance Wall Guard
        if clean_side == "LONG":
            obi_ok = obi >= thr.min_obi_for_long
            obi_thr = f">= {thr.min_obi_for_long:+.2f}"
        else:
            obi_ok = obi <= thr.max_obi_for_short
            obi_thr = f"<= {thr.max_obi_for_short:+.2f}"
        checks.append(
            {
                "name": "OBI_WALL_GUARD",
                "passed": obi_ok,
                "value": f"{obi:+.2f}",
                "threshold": obi_thr,
            }
        )
        if not obi_ok:
            failed.append(
                f"Order book wall berlawanan untuk {clean_side} {symbol} (OBI {obi:+.2f}, batas {obi_thr})."
            )

    # 4. Deterministic Extreme Funding & OI Guard
    if derivatives:
        fr_raw = derivatives.get("funding_rate")
        if fr_raw is None and derivatives.get("funding_rate_pct") is not None:
            fr_raw = float(derivatives["funding_rate_pct"]) / 100.0
        oi_raw = derivatives.get("oi_change_24h")
        if oi_raw is None and derivatives.get("oi_change_24h_pct") is not None:
            oi_raw = float(derivatives["oi_change_24h_pct"]) / 100.0
        fr = float(fr_raw or 0.0)
        oi_chg = float(oi_raw or 0.0)
        funding_ok = True
        if clean_side == "LONG" and fr > thr.max_abs_funding_rate:
            funding_ok = False
            failed.append(
                f"Funding rate LONG overcrowded ({fr * 100:+.3f}% > +{thr.max_abs_funding_rate * 100:.2f}%)."
            )
        elif clean_side == "SHORT" and fr < -thr.max_abs_funding_rate:
            funding_ok = False
            failed.append(
                f"Risiko short squeeze ekstrem (funding {fr * 100:+.3f}% < -{thr.max_abs_funding_rate * 100:.2f}%)."
            )
        checks.append(
            {
                "name": "FUNDING_CROWDING",
                "passed": funding_ok,
                "value": f"{fr * 100:+.3f}%",
                "threshold": f"|fr| <= {thr.max_abs_funding_rate * 100:.2f}%",
            }
        )

        oi_ok = abs(oi_chg) <= thr.max_oi_spike_pct
        checks.append(
            {
                "name": "OI_BLOWOFF_GUARD",
                "passed": oi_ok,
                "value": f"{oi_chg * 100:+.1f}%",
                "threshold": f"|OI| <= {thr.max_oi_spike_pct * 100:.0f}%",
            }
        )
        if not oi_ok:
            failed.append(
                f"Lonjakan Open Interest ekstrem pada {symbol} ({oi_chg * 100:+.1f}% > {thr.max_oi_spike_pct * 100:.0f}%)."
            )

    # 5. Per-Symbol Anti-Whipsaw Cooldown (consecutive stop losses on THIS symbol)
    whipsaw_ok = True
    sl_streak = 0
    latest_sl_time: datetime | None = None
    for t in (recent_symbol_trades or []):
        reason_u = str(t.get("reason") or "").upper()
        pnl = float(t.get("realized_pnl") or 0.0)
        if "STOP_LOSS" in reason_u and pnl < 0.0:
            sl_streak += 1
            if latest_sl_time is None:
                latest_sl_time = _parse_iso_utc(t.get("closed_at"))
        else:
            break

    rem_min = 0
    if sl_streak >= thr.whipsaw_sl_limit and latest_sl_time is not None:
        unlock_at = latest_sl_time + timedelta(minutes=int(thr.whipsaw_cooldown_minutes))
        if now < unlock_at:
            whipsaw_ok = False
            rem_min = max(1, int((unlock_at - now).total_seconds() // 60))
            failed.append(
                f"Anti-Whipsaw Cooldown {symbol}: {sl_streak}x Stop-Loss beruntun ({rem_min} menit tersisa)."
            )
    checks.append(
        {
            "name": "ANTI_WHIPSAW",
            "passed": whipsaw_ok,
            "value": f"{sl_streak} SL streak",
            "threshold": f"< {thr.whipsaw_sl_limit} SL / {thr.whipsaw_cooldown_minutes}m",
        }
    )

    passed = len(failed) == 0
    if passed:
        summary = f"VET OK · spread {spread_pct * 100:.2f}% · OBI {obi:+.2f}"
    else:
        summary = failed[0]

    return VettingResult(
        passed=passed,
        checks=checks,
        failed_reasons=failed,
        spread_pct=spread_pct,
        bid_depth_usd=bid_depth,
        ask_depth_usd=ask_depth,
        obi=obi,
        summary=summary,
    )
