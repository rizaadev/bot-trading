"""Telegram Bot API and Discord Webhook notification service."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

import httpx

logger = logging.getLogger(__name__)

LEVEL_COLORS = {
    "success": 0x10B981,  # emerald
    "danger": 0xF43F5E,   # rose
    "warning": 0xF59E0B,  # amber
    "info": 0x38BDF8,     # cyan
}

LEVEL_EMOJI = {
    "success": "🟢",
    "danger": "🔴",
    "warning": "🟠",
    "info": "🔵",
}


class NotificationService:
    """Dispatches structured alerts to Telegram and/or Discord without blocking trading."""

    def __init__(
        self,
        telegram_bot_token: str = "",
        telegram_chat_id: str = "",
        discord_webhook_url: str = "",
        notify_on_trade: bool = True,
        notify_on_veto: bool = True,
        notify_on_risk_alert: bool = True,
        notify_daily_summary: bool = True,
        http_client: Any | None = None,
    ) -> None:
        self.telegram_bot_token = telegram_bot_token.strip()
        self.telegram_chat_id = telegram_chat_id.strip()
        self.discord_webhook_url = discord_webhook_url.strip()
        self.notify_on_trade = bool(notify_on_trade)
        self.notify_on_veto = bool(notify_on_veto)
        self.notify_on_risk_alert = bool(notify_on_risk_alert)
        self.notify_daily_summary = bool(notify_daily_summary)
        self._injected_client = http_client

    @property
    def telegram_enabled(self) -> bool:
        return bool(self.telegram_bot_token and self.telegram_chat_id)

    @property
    def discord_enabled(self) -> bool:
        return bool(self.discord_webhook_url)

    @property
    def any_channel_enabled(self) -> bool:
        return self.telegram_enabled or self.discord_enabled

    def reconfigure(
        self,
        telegram_bot_token: str | None = None,
        telegram_chat_id: str | None = None,
        discord_webhook_url: str | None = None,
        notify_on_trade: bool | None = None,
        notify_on_veto: bool | None = None,
        notify_on_risk_alert: bool | None = None,
        notify_daily_summary: bool | None = None,
    ) -> None:
        if telegram_bot_token is not None:
            self.telegram_bot_token = telegram_bot_token.strip()
        if telegram_chat_id is not None:
            self.telegram_chat_id = telegram_chat_id.strip()
        if discord_webhook_url is not None:
            self.discord_webhook_url = discord_webhook_url.strip()
        if notify_on_trade is not None:
            self.notify_on_trade = bool(notify_on_trade)
        if notify_on_veto is not None:
            self.notify_on_veto = bool(notify_on_veto)
        if notify_on_risk_alert is not None:
            self.notify_on_risk_alert = bool(notify_on_risk_alert)
        if notify_daily_summary is not None:
            self.notify_daily_summary = bool(notify_daily_summary)

    def send(
        self,
        title: str,
        body: str,
        level: str = "info",
        fields: list[tuple[str, str]] | None = None,
    ) -> dict[str, Any]:
        """Send an alert to all configured channels and return per-channel status."""
        results: dict[str, Any] = {
            "telegram": {"sent": False, "detail": "not_configured"},
            "discord": {"sent": False, "detail": "not_configured"},
        }
        if not self.any_channel_enabled:
            return results

        if self.telegram_enabled:
            results["telegram"] = self._send_telegram(title, body, level, fields or [])
        if self.discord_enabled:
            results["discord"] = self._send_discord(title, body, level, fields or [])
        return results

    def _post_json(self, url: str, payload: dict[str, Any]) -> tuple[bool, str]:
        try:
            if self._injected_client is not None:
                resp = self._injected_client.post(url, json=payload, timeout=6.0)
            else:
                with httpx.Client(timeout=6.0) as client:
                    resp = client.post(url, json=payload)
            if 200 <= resp.status_code < 300:
                return True, f"HTTP {resp.status_code}"
            return False, f"HTTP {resp.status_code}: {resp.text[:160]}"
        except Exception as exc:  # noqa: BLE001
            logger.warning("Notification POST failed (%s): %s", url.split("/")[2] if "://" in url else url, exc)
            return False, str(exc)

    def _send_telegram(
        self, title: str, body: str, level: str, fields: list[tuple[str, str]]
    ) -> dict[str, Any]:
        emoji = LEVEL_EMOJI.get(level, "🔵")
        lines = [f"{emoji} *{title}*", "", body]
        if fields:
            lines.append("")
            for k, v in fields:
                lines.append(f"• *{k}:* `{v}`")
        text = "\n".join(lines)
        url = f"https://api.telegram.org/bot{self.telegram_bot_token}/sendMessage"
        ok, detail = self._post_json(
            url,
            {
                "chat_id": self.telegram_chat_id,
                "text": text,
                "parse_mode": "Markdown",
                "disable_web_page_preview": True,
            },
        )
        return {"sent": ok, "detail": detail}

    def _send_discord(
        self, title: str, body: str, level: str, fields: list[tuple[str, str]]
    ) -> dict[str, Any]:
        embed: dict[str, Any] = {
            "title": f"{LEVEL_EMOJI.get(level, '🔵')} {title}",
            "description": body[:2000],
            "color": LEVEL_COLORS.get(level, 0x38BDF8),
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "footer": {"text": "Octaviq Hybrid Crypto Bot"},
        }
        if fields:
            embed["fields"] = [{"name": k, "value": str(v), "inline": True} for k, v in fields[:12]]
        ok, detail = self._post_json(self.discord_webhook_url, {"embeds": [embed]})
        return {"sent": ok, "detail": detail}

    # ---------------- Semantic Event Helpers ----------------

    def notify_entry(
        self,
        symbol: str,
        entry_price: float,
        qty: float,
        stop_loss: float,
        take_profit: float,
        ml_prob: float,
        regime: str,
        ai_decision: str,
        broker_mode: str,
        reasoning: str,
    ) -> dict[str, Any] | None:
        if not self.notify_on_trade or not self.any_channel_enabled:
            return None
        return self.send(
            title=f"BUY OPENED · {symbol} ({broker_mode})",
            body=reasoning[:360],
            level="success",
            fields=[
                ("Entry", f"${entry_price:,.4f}"),
                ("Qty", f"{qty:.6f}"),
                ("Stop-Loss", f"${stop_loss:,.4f}"),
                ("Take-Profit", f"${take_profit:,.4f}"),
                ("Blended Prob", f"{ml_prob:.1%}"),
                ("Regime / AI", f"{regime} · {ai_decision}"),
            ],
        )

    def notify_exit(
        self,
        symbol: str,
        entry_price: float,
        exit_price: float,
        realized_pnl: float,
        realized_pnl_pct: float,
        reason: str,
        broker_mode: str,
    ) -> dict[str, Any] | None:
        if not self.notify_on_trade or not self.any_channel_enabled:
            return None
        level = "success" if realized_pnl >= 0 else "danger"
        sign = "+" if realized_pnl >= 0 else ""
        return self.send(
            title=f"POSITION CLOSED · {symbol} ({reason})",
            body=f"Eksekusi tutup posisi via {broker_mode} dengan hasil {sign}${realized_pnl:,.2f} ({sign}{realized_pnl_pct:.2f}%).",
            level=level,
            fields=[
                ("Entry", f"${entry_price:,.4f}"),
                ("Exit", f"${exit_price:,.4f}"),
                ("Realized PnL", f"{sign}${realized_pnl:,.2f} ({sign}{realized_pnl_pct:.2f}%)"),
                ("Alasan", reason),
            ],
        )

    def notify_ai_veto(
        self, symbol: str, ml_prob: float, price: float, regime: str, reasoning: str
    ) -> dict[str, Any] | None:
        if not self.notify_on_veto or not self.any_channel_enabled:
            return None
        return self.send(
            title=f"AI VETO · {symbol}",
            body=reasoning[:400],
            level="warning",
            fields=[
                ("Harga", f"${price:,.4f}"),
                ("ML Signal Prob", f"{ml_prob:.1%}"),
                ("Regime", regime),
            ],
        )

    def notify_risk_or_drift(
        self, title: str, message: str, level: str = "warning", fields: list[tuple[str, str]] | None = None
    ) -> dict[str, Any] | None:
        if not self.notify_on_risk_alert or not self.any_channel_enabled:
            return None
        return self.send(title=title, body=message, level=level, fields=fields)

    def notify_daily_report(self, summary: dict[str, Any], force: bool = False) -> dict[str, Any] | None:
        if (not force and not self.notify_daily_summary) or not self.any_channel_enabled:
            return None
        pnl = float(summary.get("total_pnl", 0.0))
        level = "success" if pnl >= 0 else "warning"
        qt = summary.get("quant_telemetry") or {}
        ms = qt.get("equity_milestones") or {}
        crew = qt.get("strategy_crew") or []
        fn = qt.get("funnel") or {}
        fields = [
            ("Total Equity", f"${summary.get('equity', 0):,.2f} ({float(ms.get('current_multiple', 1.0)):.2f}x)"),
            ("Available Cash", f"${summary.get('cash', 0):,.2f}"),
            ("Total PnL", f"{pnl:+,.2f} ({summary.get('total_pnl_pct', 0):+.2f}%)"),
            ("Daily PnL", f"{summary.get('daily_pnl_pct', 0):+.2f}%"),
            ("Drawdown", f"{summary.get('drawdown_pct', 0):.2f}%"),
            ("Win Rate", f"{summary.get('win_rate_pct', 0):.1f}% ({summary.get('total_trades', 0)} trades)"),
        ]
        if fn:
            fields.append(
                ("Decision Funnel", f"{fn.get('cycles_count', 0)} cycles · pass {fn.get('pass_rate_pct', 0):.1f}%")
            )
        if crew:
            top_c = max(crew, key=lambda c: float(c.get("total_pnl", 0.0)))
            fields.append(
                ("Top Crew", f"{top_c['name']} (${float(top_c.get('total_pnl', 0)):+,.2f} · {top_c['status']})")
            )
        return self.send(
            title="Ringkasan Harian Portofolio Octaviq v7.3",
            body=f"Mode: {summary.get('mode', 'PAPER_LOCAL')} | Status Bot: {'Aktif' if summary.get('bot_running') else 'Dijeda'}",
            level=level,
            fields=fields,
        )

    def send_test_alert(self) -> dict[str, Any]:
        return self.send(
            title="Test Koneksi Notifikasi Octaviq",
            body="Notifikasi Telegram/Discord berhasil terhubung ke AI Crypto Trading Bot lokal kamu.",
            level="info",
            fields=[("Status", "OK"), ("Mode", "Safe Paper/Testnet")],
        )
