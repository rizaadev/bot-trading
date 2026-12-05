"""Macro Economic Calendar Guardrails (Official FOMC, US CPI, DST-aware NFP, BI-Rate windows)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from bot.data.instruments import resolve_instrument

_NY_TZ = ZoneInfo("America/New_York")

# Official Federal Reserve FOMC decision dates (Statement released 14:00 America/New_York)
OFFICIAL_FOMC_DATES: tuple[tuple[int, int, int], ...] = (
    # 2025
    (2025, 1, 29),
    (2025, 3, 19),
    (2025, 5, 7),
    (2025, 6, 18),
    (2025, 7, 30),
    (2025, 9, 17),
    (2025, 10, 29),
    (2025, 12, 10),
    # 2026
    (2026, 1, 28),
    (2026, 3, 18),
    (2026, 4, 29),
    (2026, 6, 17),
    (2026, 7, 29),
    (2026, 9, 16),
    (2026, 10, 28),
    (2026, 12, 9),
    # 2027
    (2027, 1, 27),
    (2027, 3, 17),
    (2027, 4, 28),
    (2027, 6, 9),
    (2027, 7, 28),
    (2027, 9, 15),
    (2027, 10, 27),
    (2027, 11, 17),
)

# Official US BLS Consumer Price Index (CPI) release dates (08:30 America/New_York)
OFFICIAL_US_CPI_DATES: tuple[tuple[int, int, int], ...] = (
    # 2026
    (2026, 1, 13),
    (2026, 2, 13),
    (2026, 3, 11),
    (2026, 4, 10),
    (2026, 5, 12),
    (2026, 6, 10),
    (2026, 7, 14),
    (2026, 8, 12),
    (2026, 9, 11),
    (2026, 10, 14),
    (2026, 11, 10),
    (2026, 12, 10),
)


def _ny_to_utc(year: int, month: int, day: int, hour: int, minute: int) -> datetime:
    """Convert America/New_York wall-clock release time to exact UTC (handles EST/EDT DST)."""
    local_dt = datetime(year, month, day, hour, minute, tzinfo=_NY_TZ)
    return local_dt.astimezone(timezone.utc)


@dataclass(frozen=True)
class MacroEvent:
    """High-impact macroeconomic release window."""

    name: str
    timestamp_utc: datetime
    impact: str = "HIGH"  # "HIGH" | "MEDIUM"
    asset_classes: tuple[str, ...] = ("crypto", "equity", "etf", "forex", "commodity")
    region: str = "US"

    def to_dict(self, now_utc: datetime) -> dict[str, Any]:
        delta_min = round((self.timestamp_utc - now_utc).total_seconds() / 60.0, 1)
        return {
            "name": self.name,
            "region": self.region,
            "impact": self.impact,
            "timestamp_utc": self.timestamp_utc.replace(microsecond=0).isoformat(),
            "minutes_until": delta_min,
            "asset_classes": list(self.asset_classes),
        }


@dataclass
class MacroGuardResult:
    """Evaluation output for pre-trade macro event blackout & volatility awareness."""

    allowed: bool
    enabled: bool
    blackout_minutes: int
    active_event: dict[str, Any] | None = None
    post_event: dict[str, Any] | None = None
    sl_tighten_factor: float = 1.0
    reason: str = "OK"
    upcoming_events: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "allowed": self.allowed,
            "enabled": self.enabled,
            "blackout_minutes": self.blackout_minutes,
            "active_event": self.active_event,
            "post_event": self.post_event,
            "sl_tighten_factor": round(self.sl_tighten_factor, 2),
            "reason": self.reason,
            "upcoming_events": list(self.upcoming_events),
        }


def _nth_weekday_of_month_ny(year: int, month: int, weekday: int, n: int, hour: int, minute: int) -> datetime:
    """Return the n-th occurrence of weekday (Mon=0..Sun=6) in NY local time converted to UTC."""
    first = datetime(year, month, 1, hour, minute, tzinfo=_NY_TZ)
    offset = (weekday - first.weekday()) % 7
    day = 1 + offset + (n - 1) * 7
    return _ny_to_utc(year, month, day, hour, minute)


def _nth_weekday_of_month(year: int, month: int, weekday: int, n: int, hour: int, minute: int) -> datetime:
    """Return the n-th occurrence (1-indexed) of weekday (Mon=0..Sun=6) in given month (UTC)."""
    first = datetime(year, month, 1, hour, minute, tzinfo=timezone.utc)
    offset = (weekday - first.weekday()) % 7
    day = 1 + offset + (n - 1) * 7
    return datetime(year, month, day, hour, minute, tzinfo=timezone.utc)


def generate_recurring_macro_events(
    ref_utc: datetime | None = None,
    months_ahead: int = 2,
) -> list[MacroEvent]:
    """Build official FOMC/CPI + DST-accurate NFP/BI-Rate macro windows around reference UTC time."""
    now = (ref_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    events: list[MacroEvent] = []
    all_global = ("crypto", "equity", "etf", "forex", "commodity")

    base_ym = now.year * 12 + (now.month - 1)
    target_months: set[tuple[int, int]] = set()
    for offset in range(-1, months_ahead + 1):
        ym = base_ym + offset
        yr, mo = divmod(ym, 12)
        mo += 1
        target_months.add((yr, mo))
        # 1. US Non-Farm Payrolls (First Friday 08:30 America/New_York -> 12:30/13:30 UTC)
        events.append(
            MacroEvent(
                name="US Non-Farm Payrolls (NFP)",
                timestamp_utc=_nth_weekday_of_month_ny(yr, mo, weekday=4, n=1, hour=8, minute=30),
                impact="HIGH",
                asset_classes=all_global,
                region="US",
            )
        )
        # 2. Bank Indonesia BI-Rate Decision (Third Wednesday 07:30 UTC / 14:30 WIB)
        events.append(
            MacroEvent(
                name="Bank Indonesia BI-Rate Decision",
                timestamp_utc=_nth_weekday_of_month(yr, mo, weekday=2, n=3, hour=7, minute=30),
                impact="HIGH",
                asset_classes=("equity", "forex"),
                region="ID",
            )
        )

    # 3. Official FOMC Rate Decisions (8x/year at 14:00 America/New_York)
    fomc_months_covered = {(y, m) for y, m, _ in OFFICIAL_FOMC_DATES}
    for yr, mo, dy in OFFICIAL_FOMC_DATES:
        if (yr, mo) in target_months:
            events.append(
                MacroEvent(
                    name="FOMC Policy Decision",
                    timestamp_utc=_ny_to_utc(yr, mo, dy, 14, 0),
                    impact="HIGH",
                    asset_classes=all_global,
                    region="US",
                )
            )

    # 4. Official US CPI Releases (08:30 America/New_York)
    cpi_months_covered = {(y, m) for y, m, _ in OFFICIAL_US_CPI_DATES}
    for yr, mo, dy in OFFICIAL_US_CPI_DATES:
        if (yr, mo) in target_months:
            events.append(
                MacroEvent(
                    name="US CPI Inflation Release",
                    timestamp_utc=_ny_to_utc(yr, mo, dy, 8, 30),
                    impact="HIGH",
                    asset_classes=all_global,
                    region="US",
                )
            )

    # For months outside embedded official tables (e.g. far-future backtests), only estimate CPI
    # using DST-aware 08:30 NY rather than inventing fake monthly FOMC meetings.
    for yr, mo in sorted(target_months):
        if (yr, mo) not in cpi_months_covered:
            events.append(
                MacroEvent(
                    name="US CPI Inflation Window (Est.)",
                    timestamp_utc=_nth_weekday_of_month_ny(yr, mo, weekday=2, n=2, hour=8, minute=30),
                    impact="MEDIUM",
                    asset_classes=all_global,
                    region="US",
                )
            )
        if (yr, mo) not in fomc_months_covered and mo in (1, 3, 5, 6, 7, 9, 11, 12):
            events.append(
                MacroEvent(
                    name="FOMC Policy Window (Est.)",
                    timestamp_utc=_nth_weekday_of_month_ny(yr, mo, weekday=2, n=3, hour=14, minute=0),
                    impact="MEDIUM",
                    asset_classes=all_global,
                    region="US",
                )
            )

    events.sort(key=lambda e: e.timestamp_utc)
    return events


def _parse_custom_events(raw_events: list[dict[str, Any]] | None) -> list[MacroEvent]:
    parsed: list[MacroEvent] = []
    for item in raw_events or []:
        try:
            ts = datetime.fromisoformat(str(item["timestamp_utc"]).replace("Z", "+00:00"))
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
            classes = tuple(str(c).lower() for c in (item.get("asset_classes") or ("crypto", "equity", "etf", "forex", "commodity")))
            parsed.append(
                MacroEvent(
                    name=str(item.get("name") or "Custom Macro Event"),
                    timestamp_utc=ts.astimezone(timezone.utc),
                    impact=str(item.get("impact") or "HIGH").upper(),
                    asset_classes=classes,
                    region=str(item.get("region") or "GLOBAL").upper(),
                )
            )
        except Exception:  # noqa: BLE001
            continue
    return parsed


def generate_macro_events_for_range(
    start_utc: datetime,
    end_utc: datetime,
) -> list[MacroEvent]:
    """Generate official/DST-aware macro windows spanning [start_utc, end_utc] once."""
    s = start_utc.astimezone(timezone.utc)
    e = end_utc.astimezone(timezone.utc)
    if e < s:
        s, e = e, s
    months_span = max(1, (e.year - s.year) * 12 + (e.month - s.month) + 1)
    return generate_recurring_macro_events(ref_utc=s, months_ahead=months_span)


def _event_applies_to_spec(ev: MacroEvent, spec: Any | None) -> bool:
    if spec is None:
        return True
    if ev.region == "ID":
        return spec.quote_currency == "IDR" or spec.market_hours_profile == "IDX"
    return spec.asset_class in ev.asset_classes


def find_post_macro_event(
    symbol: str | None = None,
    now_utc: datetime | None = None,
    *,
    blackout_minutes: int = 30,
    post_window_minutes: int = 180,
    events: list[MacroEvent] | None = None,
) -> dict[str, Any] | None:
    """Return event metadata if ``now_utc`` sits in the post-release drift window after blackout."""
    now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    bm = max(5, min(180, int(blackout_minutes or 30)))
    pw = max(bm + 30, int(post_window_minutes or 180))
    spec = resolve_instrument(symbol) if symbol else None
    all_ev = events if events is not None else generate_recurring_macro_events(now, months_ahead=1)

    latest_post: MacroEvent | None = None
    latest_since = 0.0
    for ev in all_ev:
        if not _event_applies_to_spec(ev, spec):
            continue
        diff_min = (ev.timestamp_utc - now).total_seconds() / 60.0
        if -bm <= diff_min <= bm:
            return None
        since_min = -diff_min
        if bm < since_min <= pw:
            if latest_post is None or since_min < latest_since:
                latest_post = ev
                latest_since = since_min
    if latest_post is None:
        return None
    out = latest_post.to_dict(now)
    out["minutes_since"] = round(latest_since, 1)
    return out


def evaluate_macro_event_guard(
    symbol: str | None = None,
    now_utc: datetime | None = None,
    enabled: bool = True,
    blackout_minutes: int = 30,
    custom_events: list[dict[str, Any]] | None = None,
) -> MacroGuardResult:
    """Check whether a high-impact macro release blackout currently affects the instrument."""
    now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    bm = max(5, min(180, int(blackout_minutes or 30)))
    spec = resolve_instrument(symbol) if symbol else None

    all_events = generate_recurring_macro_events(now, months_ahead=2) + _parse_custom_events(custom_events)
    all_events.sort(key=lambda e: e.timestamp_utc)

    horizon_end = now + timedelta(days=35)
    upcoming = [
        ev.to_dict(now)
        for ev in all_events
        if _event_applies_to_spec(ev, spec)
        and (ev.timestamp_utc >= now - timedelta(minutes=bm))
        and (ev.timestamp_utc <= horizon_end)
    ][:6]

    post_ev = find_post_macro_event(symbol, now, blackout_minutes=bm, events=all_events)

    if not enabled:
        return MacroGuardResult(
            allowed=True,
            enabled=False,
            blackout_minutes=bm,
            post_event=post_ev,
            reason="Macro Calendar Guard nonaktif.",
            upcoming_events=upcoming,
        )

    active_ev: MacroEvent | None = None
    approaching_ev: MacroEvent | None = None
    for ev in all_events:
        if not _event_applies_to_spec(ev, spec):
            continue
        diff_min = (ev.timestamp_utc - now).total_seconds() / 60.0
        if -bm <= diff_min <= bm:
            active_ev = ev
            break
        if bm < diff_min <= (bm * 2.0) and approaching_ev is None:
            approaching_ev = ev

    if active_ev is not None:
        ev_dict = active_ev.to_dict(now)
        mins = ev_dict["minutes_until"]
        timing = f"dalam {mins:.0f}m" if mins >= 0 else f"{abs(mins):.0f}m lalu"
        return MacroGuardResult(
            allowed=False,
            enabled=True,
            blackout_minutes=bm,
            active_event=ev_dict,
            post_event=None,
            sl_tighten_factor=0.80,
            reason=f"Macro Blackout aktif: {active_ev.name} ({timing}, jendela ±{bm}m).",
            upcoming_events=upcoming,
        )

    if approaching_ev is not None:
        ev_dict = approaching_ev.to_dict(now)
        return MacroGuardResult(
            allowed=True,
            enabled=True,
            blackout_minutes=bm,
            active_event=ev_dict,
            post_event=post_ev,
            sl_tighten_factor=0.85,
            reason=f"Mendekati {approaching_ev.name} ({ev_dict['minutes_until']:.0f}m lagi) — SL diketatkan.",
            upcoming_events=upcoming,
        )

    return MacroGuardResult(
        allowed=True,
        enabled=True,
        blackout_minutes=bm,
        post_event=post_ev,
        reason="Tidak ada jadwal rilis makro berisiko tinggi saat ini.",
        upcoming_events=upcoming,
    )
