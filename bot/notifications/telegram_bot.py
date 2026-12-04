"""2-Way Telegram Remote Control Bot (Octaviq v7.3): strictly authorized operator commands."""

from __future__ import annotations

import asyncio
import html
import logging
from datetime import datetime, timezone
from typing import Any

import httpx

from bot.quant.strategy_crew import CREW_DEFINITIONS

logger = logging.getLogger(__name__)


def _utc_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class TelegramCommandBot:
    """Async long-polling Telegram bot executing operator commands for the trading engine."""

    def __init__(
        self,
        bot_token: str = "",
        allowed_chat_id: str = "",
        enabled: bool = True,
        engine: Any | None = None,
        http_client: Any | None = None,
        poll_timeout_sec: int = 20,
    ) -> None:
        self.bot_token = bot_token.strip()
        self.allowed_chat_id = str(allowed_chat_id or "").strip()
        self.enabled = bool(enabled)
        self.engine = engine
        self._http_client = http_client
        self.poll_timeout_sec = max(1, int(poll_timeout_sec))

        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()
        self._offset: int | None = None
        self.running: bool = False
        self.commands_handled: int = 0
        self.ignored_unauthorized: int = 0
        self.last_command_at: str | None = None
        self.last_error: str | None = None

    @property
    def configured(self) -> bool:
        return bool(self.bot_token and self.allowed_chat_id)

    @property
    def should_run(self) -> bool:
        return bool(self.enabled and self.configured)

    def status_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "configured": self.configured,
            "running": self.running,
            "commands_handled": self.commands_handled,
            "ignored_unauthorized": self.ignored_unauthorized,
            "last_command_at": self.last_command_at,
            "last_error": self.last_error,
        }

    async def start(self) -> None:
        if not self.should_run:
            self.running = False
            return
        if self._task is not None and not self._task.done():
            return
        self._stop_event.clear()
        self.running = True
        self._task = asyncio.create_task(self._poll_loop(), name="telegram-2way-bot")

    async def stop(self) -> None:
        self._stop_event.set()
        self.running = False
        if self._task is not None and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self._task = None

    async def reconfigure(
        self,
        bot_token: str | None = None,
        allowed_chat_id: str | None = None,
        enabled: bool | None = None,
    ) -> None:
        restart = False
        if bot_token is not None and bot_token.strip() != self.bot_token:
            self.bot_token = bot_token.strip()
            self._offset = None
            restart = True
        if allowed_chat_id is not None and str(allowed_chat_id).strip() != self.allowed_chat_id:
            self.allowed_chat_id = str(allowed_chat_id).strip()
        if enabled is not None and bool(enabled) != self.enabled:
            self.enabled = bool(enabled)
            restart = True

        if not self.should_run:
            await self.stop()
        elif restart or not self.running:
            await self.stop()
            await self.start()

    def is_authorized_chat(self, chat_id: str | int) -> bool:
        return bool(self.allowed_chat_id) and str(chat_id).strip() == self.allowed_chat_id

    async def _send_reply(self, chat_id: str, text: str) -> bool:
        if not self.bot_token or not text:
            return False
        url = f"https://api.telegram.org/bot{self.bot_token}/sendMessage"
        payload = {
            "chat_id": chat_id,
            "text": text[:3900],
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        try:
            if self._http_client is not None:
                resp = await self._http_client.post(url, json=payload, timeout=10.0)
                return int(getattr(resp, "status_code", 200)) < 400
            async with httpx.AsyncClient(timeout=12.0) as client:
                resp = await client.post(url, json=payload)
                return resp.status_code < 400
        except Exception as exc:  # noqa: BLE001
            self.last_error = f"Telegram send failed: {exc}"
            logger.warning("Telegram reply error: %s", exc)
            return False

    async def handle_text_command(self, chat_id: str | int, text: str) -> str | None:
        """Process one incoming command string if authorized; return formatted HTML reply or None."""
        clean_chat = str(chat_id).strip()
        if not self.is_authorized_chat(clean_chat):
            self.ignored_unauthorized += 1
            logger.warning("Ignored unauthorized Telegram chat_id=%s", clean_chat)
            return None

        raw = (text or "").strip()
        if not raw.startswith("/"):
            return None

        cmd = raw.split()[0].split("@")[0].lower()
        self.commands_handled += 1
        self.last_command_at = _utc_iso()

        if self.engine is None:
            return "<b>Octaviq</b>: Trading engine belum siap."

        if cmd in ("/start", "/help"):
            summary = await asyncio.to_thread(self.engine.get_portfolio_summary, False)
            state_txt = "RUNNING" if summary.get("bot_running") else "PAUSED"
            return (
                "<b>Octaviq v7.3 // Remote Control</b>\n"
                f"Status: <code>{state_txt}</code> · Mode: <code>{summary.get('mode')}</code>\n\n"
                "<b>Perintah Tersedia:</b>\n"
                "• <code>/status</code> — Ringkasan ekuitas, milestone, WS &amp; risk\n"
                "• <code>/crew</code> — Status &amp; PnL Multi-Strategy Crew\n"
                "• <code>/funnel</code> — Statistik Decision Funnel &amp; penolakan\n"
                "• <code>/health</code> — Watchdog 24×7, heartbeat, DB &amp; konektivitas\n"
                "• <code>/positions</code> — Daftar posisi terbuka + uPnL\n"
                "• <code>/close BTC/USDT</code> atau <code>/close all</code> — Tutup posisi manual\n"
                "• <code>/pnl</code> — Win rate, Profit Factor, Realized PnL\n"
                "• <code>/preset</code> atau <code>/preset all_weather</code> — Ganti preset multi-aset\n"
                "• <code>/macro</code> — Jadwal Macro Calendar &amp; status blackout\n"
                "• <code>/retrain</code> — Latih ulang model watchlist aktif\n"
                "• <code>/scan</code> — Scan top koin likuid &amp; momentum\n"
                "• <code>/cycle</code> — Jalankan 1 siklus analisa sekarang\n"
                "• <code>/resume</code> — Aktifkan loop bot 24×7\n"
                "• <code>/pause</code> — Jeda loop bot sementara\n"
                "• <code>/kill</code> — Aktifkan Emergency Kill-Switch\n"
                "• <code>/unkill</code> — Nonaktifkan Kill-Switch"
            )

        if cmd == "/status":
            s = await asyncio.to_thread(self.engine.get_portfolio_summary, False)
            ws_mkt = f"ON ({s.get('ws_feed_provider', '').upper()})" if s.get("ws_feed_connected") else "POLL"
            user_ws = "LIVE" if (s.get("user_ws_stream") or {}).get("connected") else "IDLE"
            state_txt = "RUNNING" if s.get("bot_running") else "PAUSED"
            ks_txt = "ACTIVE" if s.get("kill_switch") else "OFF"
            wd_restarts = getattr(self.engine, "watchdog_restarts", 0)
            qt = s.get("quant_telemetry") or {}
            ms = qt.get("equity_milestones") or {}
            crew = qt.get("strategy_crew") or []
            active_crew = sum(1 for c in crew if c.get("status") == "ACTIVE")
            mult_txt = f"{float(ms.get('current_multiple', 1.0)):.2f}x → {ms.get('next_target_multiple', 1.05)}x"
            return (
                "<b>Octaviq v7.3 // LIVE STATUS</b>\n"
                f"Bot: <code>{state_txt}</code> · Kill-Switch: <code>{ks_txt}</code>\n"
                f"Mode: <code>{s.get('mode')}</code> ({str(s.get('market_type', 'spot')).upper()})\n"
                f"Equity: <b>${s.get('equity', 0):,.2f}</b> ({mult_txt}) · Cash: ${s.get('cash', 0):,.2f}\n"
                f"Daily PnL: <code>${s.get('daily_pnl', 0):+,.2f} ({s.get('daily_pnl_pct', 0):+.2f}%)</code>\n"
                f"Total PnL: <code>${s.get('total_pnl', 0):+,.2f} ({s.get('total_pnl_pct', 0):+.2f}%)</code>\n"
                f"Open Pos: <code>{s.get('open_positions_count', 0)}</code> · Crew: <code>{active_crew}/{len(crew) or len(CREW_DEFINITIONS)} ACTIVE</code>\n"
                f"Market WS: <code>{ws_mkt}</code> · User WS: <code>{user_ws}</code> · WD: <code>{wd_restarts}</code>"
            )

        if cmd == "/crew":
            s = await asyncio.to_thread(self.engine.get_portfolio_summary, False)
            crew = (s.get("quant_telemetry") or {}).get("strategy_crew") or []
            if not crew:
                return "<b>Octaviq // STRATEGY CREW</b>\nData Strategy Crew belum tersedia."
            lines = ["<b>Octaviq v7.3 // STRATEGY CREW</b>"]
            for c in crew:
                pnl = float(c.get("total_pnl", 0.0))
                hold = ", ".join(c.get("holding_symbols") or []) or "idle"
                lines.append(
                    f"• <b>{html.escape(str(c['name']))}</b> [<code>{html.escape(str(c['status']))}</code> · {c['sleeve_weight_pct']}%]\n"
                    f"  Trades: <code>{c['trades']}</code> · WR: <code>{c['win_rate_pct']}%</code> · PnL: <code>${pnl:+,.2f}</code>\n"
                    f"  SL×{c.get('sl_mult_factor', 1.0)} TP×{c.get('tp_mult_factor', 1.0)} · Hold: <code>{html.escape(str(hold))}</code>"
                )
            return "\n".join(lines)

        if cmd == "/funnel":
            s = await asyncio.to_thread(self.engine.get_portfolio_summary, False)
            fn = (s.get("quant_telemetry") or {}).get("funnel") or {}
            stages = fn.get("stages") or []
            lines = [
                f"<b>Octaviq v7.3 // DECISION FUNNEL</b>",
                f"Siklus: <code>{fn.get('cycles_count', 0)}</code> · Pass Rate: <code>{fn.get('pass_rate_pct', 0):.2f}%</code>",
            ]
            for st in stages:
                lines.append(f"• {st['label']}: <b>{st['session']}</b> (siklus terakhir: {st['last_cycle']})")
            rejs = fn.get("rejections") or {}
            if rejs:
                top_rej = ", ".join(f"{k}={v}" for k, v in list(rejs.items())[:5])
                lines.append(f"\nPenolakan: <code>{top_rej}</code>")
            return "\n".join(lines)

        if cmd == "/health":
            ops = await asyncio.to_thread(self.engine.get_ops_health)
            wd = ops.get("watchdog") or {}
            ai_st = ops.get("ai_providers") or {}
            ai_provs = [p for p in (ai_st.get("providers") or []) if p.get("configured")]
            ready_cnt = sum(1 for p in ai_provs if str(p.get("status", "")).startswith(("READY", "PARTIAL")))
            ai_label = ai_st.get("active_display") or "heuristic-fallback"
            up = int(ops.get("uptime_sec") or 0)
            h, m = up // 3600, (up % 3600) // 60
            ws_ok = "LIVE" if (ops.get("ws_stream") or {}).get("connected") else "POLL"
            uws_ok = "LIVE" if (ops.get("user_ws_stream") or {}).get("connected") else "IDLE"
            return (
                "<b>Octaviq // 24×7 HEALTH</b>\n"
                f"Version: <code>{ops.get('version')}</code> · Uptime: <code>{h}h {m}m</code>\n"
                f"Heartbeat Age: <code>{ops.get('heartbeat_age_sec')}s</code> · DB: <code>{ops.get('db_size_kb')} KB</code>\n"
                f"Watchdog Active: <code>{wd.get('active')}</code> · Restarts: <code>{wd.get('restarts', 0)}</code>\n"
                f"AI Router: <code>{ai_label}</code> ({ready_cnt}/{len(ai_provs)} ready)\n"
                f"Market WS: <code>{ws_ok}</code> · User WS: <code>{uws_ok}</code>\n"
                f"Last Error: <code>{ops.get('last_error') or 'NONE'}</code>"
            )

        if cmd == "/positions":
            s = await asyncio.to_thread(self.engine.get_portfolio_summary, False)
            positions = s.get("positions") or []
            if not positions:
                return "<b>Octaviq // POSITIONS</b>\nTidak ada posisi terbuka saat ini."
            lines = ["<b>Octaviq // OPEN POSITIONS</b>"]
            for p in positions:
                side = p.get("side", "LONG")
                lev = int(p.get("leverage", 1) or 1)
                lev_tag = f" {lev}x" if lev > 1 else ""
                lines.append(
                    f"• <b>{p['symbol']}</b> [<code>{side}{lev_tag}</code>] qty={float(p['qty']):.5f}\n"
                    f"  Entry ${float(p['entry_price']):,.2f} → Mark ${float(p.get('mark_price', p['entry_price'])):,.2f}\n"
                    f"  uPnL: <code>${float(p.get('unrealized_pnl', 0)):+,.2f} ({float(p.get('unrealized_pnl_pct', 0)):+.2f}%)</code> · SL ${float(p['stop_loss']):,.2f}"
                )
            return "\n".join(lines)

        if cmd == "/pnl":
            s = await asyncio.to_thread(self.engine.get_portfolio_summary, False)
            return (
                "<b>Octaviq // PERFORMANCE</b>\n"
                f"Total Trades: <code>{s.get('total_trades', 0)}</code>\n"
                f"Win Rate: <code>{float(s.get('win_rate_pct', 0)):.1f}%</code> · Profit Factor: <code>{float(s.get('profit_factor', 0)):.2f}</code>\n"
                f"Realized PnL: <code>${float(s.get('realized_pnl', 0)):+,.2f}</code>\n"
                f"Unrealized PnL: <code>${float(s.get('unrealized_pnl', 0)):+,.2f}</code>\n"
                f"Drawdown: <code>{float(s.get('drawdown_pct', 0)):.2f}%</code>"
            )

        if cmd == "/scan":
            res = await asyncio.to_thread(self.engine.run_scanner_sync, None, None, False)
            cands = (res.get("candidates") or [])[:5]
            if not cands:
                return "<b>Octaviq // SCANNER</b>\nBelum ada kandidat lolos filter volume minimum."
            lines = [f"<b>Octaviq // TOP SCANNER ({res.get('exchange', '').upper()})</b>"]
            for idx, c in enumerate(cands, 1):
                vol_m = float(c.get("quote_volume_usd", 0.0)) / 1_000_000.0
                lines.append(
                    f"{idx}. <b>{c['symbol']}</b> · Score <code>{c['score']}</code> · 24h <code>{c['change_24h_pct']:+.2f}%</code> · Vol ${vol_m:,.0f}M"
                )
            return "\n".join(lines)

        if cmd == "/cycle":
            res = await self.engine.run_cycle(log_neutral=False)
            evs = res.get("events") or []
            ev_txt = ", ".join(f"{e.get('symbol')}:{e.get('action')}" for e in evs[:5]) or "Tidak ada eksekusi baru"
            return (
                "<b>Octaviq // CYCLE EXECUTED</b>\n"
                f"Symbols: <code>{', '.join(res.get('symbols_scanned') or [])}</code>\n"
                f"Events: <code>{ev_txt}</code>"
            )

        if cmd == "/resume":
            s = await self.engine.start()
            return (
                "<b>Octaviq // BOT RESUMED</b>\n"
                f"Loop trading aktif 24×7 ({s.get('mode')}). Equity: <b>${s.get('equity', 0):,.2f}</b>"
            )

        if cmd == "/pause":
            s = await self.engine.pause()
            return (
                "<b>Octaviq // BOT PAUSED</b>\n"
                f"Loop otomatis dijeda. Posisi terbuka: <code>{s.get('open_positions_count', 0)}</code>"
            )

        if cmd == "/kill":
            self.engine.db.update_account_state(kill_switch=True)
            await self.engine.pause()
            return (
                "<b>Octaviq // EMERGENCY KILL-SWITCH ACTIVE</b>\n"
                "Seluruh entry baru diblokir dan loop trading telah dijeda."
            )

        if cmd == "/unkill":
            self.engine.db.update_account_state(kill_switch=False)
            return (
                "<b>Octaviq // KILL-SWITCH RELEASED</b>\n"
                "Kill-Switch dinonaktifkan. Kirim <code>/resume</code> untuk menyalakan loop trading."
            )

        if cmd == "/close":
            parts = raw.split(maxsplit=1)
            if len(parts) < 2 or not parts[1].strip():
                return "Gunakan: <code>/close BTC/USDT</code> atau <code>/close all</code>"
            target = parts[1].strip()
            if target.lower() == "all":
                positions = await asyncio.to_thread(self.engine.db.get_positions)
                if not positions:
                    return "<b>Octaviq // CLOSE ALL</b>\nTidak ada posisi terbuka."
                closed_lines = ["<b>Octaviq // CLOSED ALL POSITIONS</b>"]
                for p in positions:
                    try:
                        tr = await self.engine.manual_close_position(p["symbol"])
                        closed_lines.append(
                            f"• <code>{p['symbol']}</code> PnL: <code>${float(tr.get('realized_pnl', 0)):+,.2f} ({float(tr.get('realized_pnl_pct', 0)):+.2f}%)</code>"
                        )
                    except Exception as exc:  # noqa: BLE001
                        closed_lines.append(f"• <code>{html.escape(p['symbol'])}</code> gagal: {html.escape(str(exc))}")
                return "\n".join(closed_lines)

            from bot.data.instruments import normalize_instrument_symbol

            sym = normalize_instrument_symbol(target)
            try:
                tr = await self.engine.manual_close_position(sym)
                return (
                    f"<b>Octaviq // CLOSED {html.escape(sym)}</b>\n"
                    f"Exit: <code>{tr.get('exit_price')}</code>\n"
                    f"Realized PnL: <b>${float(tr.get('realized_pnl', 0)):+,.2f} ({float(tr.get('realized_pnl_pct', 0)):+.2f}%)</b>"
                )
            except KeyError:
                return f"Tidak ada posisi aktif untuk <code>{html.escape(sym)}</code>."
            except Exception as exc:  # noqa: BLE001
                return f"Gagal menutup <code>{html.escape(sym)}</code>: {html.escape(str(exc))}"

        if cmd == "/preset":
            from bot.data.instruments import INSTRUMENT_PRESETS

            parts = raw.split(maxsplit=1)
            if len(parts) < 2 or not parts[1].strip():
                lines = ["<b>Octaviq // MULTI-ASSET PRESETS</b>"]
                for pr in INSTRUMENT_PRESETS:
                    lines.append(f"• <code>/preset {pr['id']}</code> — <b>{pr['label']}</b> ({', '.join(pr['symbols'])})")
                return "\n".join(lines)
            req_id = parts[1].strip().lower()
            match = next((pr for pr in INSTRUMENT_PRESETS if pr["id"] == req_id), None)
            if match is None:
                valid = ", ".join(pr["id"] for pr in INSTRUMENT_PRESETS)
                return f"Preset <code>{req_id}</code> tidak dikenal. Pilihan: <code>{valid}</code>"
            syms = list(match["symbols"])
            self.engine.config.watchlist = ",".join(syms)
            self.engine.db.set_runtime_settings({"watchlist": syms})
            self.engine.ws_stream.reconfigure(exchange_id=self.engine.config.exchange_id, symbols=syms)
            return (
                f"<b>Octaviq // PRESET APPLIED: {match['label']}</b>\n"
                f"Watchlist: <code>{', '.join(syms)}</code>"
            )

        if cmd == "/macro":
            from bot.quant.macro_calendar import evaluate_macro_event_guard

            mg = evaluate_macro_event_guard(
                enabled=self.engine.config.enable_macro_calendar_guard,
                blackout_minutes=self.engine.config.macro_blackout_minutes,
            )
            st_lbl = "OPEN (AMAN)" if mg.allowed else "BLACKOUT AKTIF"
            lines = [
                f"<b>Octaviq // MACRO CALENDAR</b>",
                f"Status: <code>{st_lbl}</code> (±{mg.blackout_minutes}m) · {mg.reason}",
            ]
            for ev in mg.upcoming_events[:4]:
                hrs = float(ev.get("minutes_until", 0.0)) / 60.0
                lines.append(f"• <b>{ev['name']}</b> ({ev['region']}) — <code>{hrs:+.1f}j</code>")
            return "\n".join(lines)

        if cmd == "/retrain":
            parts = raw.split(maxsplit=1)
            if len(parts) >= 2 and parts[1].strip():
                from bot.data.instruments import normalize_instrument_symbol

                targets = [normalize_instrument_symbol(parts[1].strip())]
            else:
                targets = list(self.engine.config.watchlist_symbols)
            lines = ["<b>Octaviq // MODEL RETRAINED</b>"]
            for sym in targets[:6]:
                try:
                    res = await asyncio.to_thread(self.engine.retrain_symbol_sync, sym, None, None, "TELEGRAM_MANUAL")
                    auc = float((res.get("metrics") or {}).get("oos_roc_auc", 0.0))
                    lines.append(f"• <code>{sym}</code> — OOS ROC-AUC: <code>{auc:.3f}</code>")
                except Exception as exc:  # noqa: BLE001
                    lines.append(f"• <code>{html.escape(sym)}</code> gagal: {html.escape(str(exc))}")
            return "\n".join(lines)

        return f"Perintah tidak dikenal: <code>{html.escape(cmd)}</code>. Kirim <code>/help</code> untuk daftar perintah."

    async def process_updates_once(self) -> int:
        """Fetch pending Telegram updates once and process any authorized commands."""
        if not self.should_run:
            return 0
        url = f"https://api.telegram.org/bot{self.bot_token}/getUpdates"
        params: dict[str, Any] = {"timeout": self.poll_timeout_sec, "allowed_updates": ["message"]}
        if self._offset is not None:
            params["offset"] = self._offset

        if self._http_client is not None:
            resp = await self._http_client.get(url, params=params, timeout=float(self.poll_timeout_sec + 5))
            data = resp.json()
        else:
            async with httpx.AsyncClient(timeout=float(self.poll_timeout_sec + 8)) as client:
                resp = await client.get(url, params=params)
                resp.raise_for_status()
                data = resp.json()

        if not isinstance(data, dict) or not data.get("ok"):
            return 0

        updates = data.get("result") or []
        processed = 0
        for upd in updates:
            uid = upd.get("update_id")
            if uid is not None:
                self._offset = int(uid) + 1
            msg = upd.get("message") or {}
            chat = msg.get("chat") or {}
            chat_id = chat.get("id")
            text = msg.get("text") or ""
            if chat_id is None or not text:
                continue
            reply = await self.handle_text_command(str(chat_id), text)
            if reply:
                await self._send_reply(str(chat_id), reply)
                processed += 1
        self.last_error = None
        return processed

    async def _flush_stale_offset(self) -> None:
        if self._offset is not None or not self.should_run:
            return
        try:
            url = f"https://api.telegram.org/bot{self.bot_token}/getUpdates"
            params = {"offset": -1, "timeout": 0}
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.get(url, params=params)
                data = resp.json() if resp.status_code == 200 else {}
            results = data.get("result") or []
            if results:
                self._offset = int(results[-1]["update_id"]) + 1
        except Exception as exc:  # noqa: BLE001
            logger.debug("Telegram initial offset flush skipped: %s", exc)

    async def _poll_loop(self) -> None:
        logger.info("Telegram 2-Way Remote Control polling started.")
        if self._http_client is None:
            await self._flush_stale_offset()
        while not self._stop_event.is_set() and self.should_run:
            try:
                await self.process_updates_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                self.last_error = str(exc)
                logger.warning("Telegram 2-way poll error: %s", exc)
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=5.0)
                except asyncio.TimeoutError:
                    continue
        self.running = False
