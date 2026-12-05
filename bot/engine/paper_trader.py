"""Async real-time trading orchestrator (Octaviq v7.3: Bayesian Fusion, EV/Kelly, Vetting, Crew, Testnet)."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, timezone
from typing import Any

import numpy as np
import pandas as pd

from bot.ai.gemini_validator import GeminiTradeValidator
from bot.broker.execution import ExecutionBroker, OrderExecutionResult
from bot.config import BotConfig
from bot.data.derivatives import DerivativesDataService
from bot.data.instruments import is_market_open_utc, normalize_instrument_symbol, resolve_instrument
from bot.data.market_data import TIMEFRAME_MS, MarketDataService
from bot.data.news_feed import NewsFeedService
from bot.data.user_ws_stream import ExchangeUserDataStream, UserExecutionEvent
from bot.data.ws_stream import ExchangeWebSocketStream
from bot.database import Database, utc_now_iso, utc_today_str
from bot.engine.scanner import DynamicPairScanner
from bot.features.indicators import merge_btc_context_causal
from bot.ml.drift_monitor import ModelDriftMonitor
from bot.ml.model import SignalModelManager, evaluate_model_quality
from bot.notifications.notifier import NotificationService
from bot.notifications.telegram_bot import TelegramCommandBot
from bot.ops.production import backup_sqlite_database, list_backups
from bot.quant import (
    DecisionFunnelTracker,
    PipelineStatusTracker,
    VettingThresholds,
    bayesian_fuse_probability,
    build_crew_overview,
    compute_equity_milestones,
    compute_side_win_prob,
    compute_watchlist_correlation_matrix,
    evaluate_ev_and_kelly,
    evaluate_macro_event_guard,
    evaluate_pre_trade_vetting,
    get_crew_sl_tp_factors,
    select_crew_strategy,
)
from bot.risk.risk_manager import RiskManager, RiskParams

logger = logging.getLogger(__name__)


class PaperTradingEngine:
    """Runs live-price trading cycles across PAPER_LOCAL or verified EXCHANGE_TESTNET."""

    def __init__(
        self,
        config: BotConfig,
        db: Database,
        market_data: MarketDataService,
        news_feed: NewsFeedService,
        model_manager: SignalModelManager,
        gemini_validator: GeminiTradeValidator,
        risk_manager: RiskManager,
        on_update: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
        derivatives_service: DerivativesDataService | None = None,
        drift_monitor: ModelDriftMonitor | None = None,
        notifier: NotificationService | None = None,
        broker: ExecutionBroker | None = None,
    ) -> None:
        self.config = config
        self.db = db
        self.market_data = market_data
        self.news_feed = news_feed
        self.model_manager = model_manager
        self.gemini_validator = gemini_validator
        self.risk_manager = risk_manager
        self._on_update = on_update

        self.derivatives_service = derivatives_service or DerivativesDataService(
            db=db, offline_mode=market_data.offline_mode
        )
        self.drift_monitor = drift_monitor or ModelDriftMonitor(
            db=db,
            retrain_interval_days=config.retrain_interval_days,
            drift_accuracy_drop_pct=config.drift_accuracy_drop_pct,
            min_evaluated_predictions=config.drift_min_evaluated_predictions,
        )
        self.notifier = notifier or NotificationService(
            telegram_bot_token=config.effective_telegram_token(),
            telegram_chat_id=config.effective_telegram_chat_id(),
            discord_webhook_url=config.effective_discord_webhook(),
            notify_on_trade=config.notify_on_trade,
            notify_on_veto=config.notify_on_veto,
            notify_on_risk_alert=config.notify_on_risk_alert,
            notify_daily_summary=config.notify_daily_summary,
        )
        self.broker = broker or ExecutionBroker(
            mode=config.execution_mode,
            testnet_exchange=config.testnet_exchange,
            api_key=config.effective_testnet_key(),
            api_secret=config.effective_testnet_secret(),
            fee_rate=config.fee_rate,
            live_trading_armed=config.live_trading_armed,
            live_exchange=config.live_exchange,
            live_api_key=config.effective_live_key(),
            live_api_secret=config.effective_live_secret(),
            live_max_order_usd=config.live_max_order_usd,
            live_max_total_exposure_usd=config.live_max_total_exposure_usd,
            order_type=config.order_type,
            enable_exchange_native_sl_tp=config.enable_exchange_native_sl_tp,
            max_spread_pct=config.max_spread_pct,
            market_type=config.market_type,
            futures_leverage=config.futures_leverage,
        )

        self.ws_stream = ExchangeWebSocketStream(
            exchange_id=config.exchange_id,
            symbols=config.watchlist_symbols,
            on_tick=self._on_ws_price_tick,
            on_orderbook=self._on_ws_orderbook,
            on_trade=self._on_ws_trade,
        )
        active_ex = config.live_exchange if config.execution_mode == "EXCHANGE_LIVE" else config.testnet_exchange
        active_key = (
            config.effective_live_key()
            if config.execution_mode == "EXCHANGE_LIVE"
            else config.effective_testnet_key()
        )
        active_sec = (
            config.effective_live_secret()
            if config.execution_mode == "EXCHANGE_LIVE"
            else config.effective_testnet_secret()
        )
        self.user_ws_stream = ExchangeUserDataStream(
            execution_mode=config.execution_mode,
            exchange_id=active_ex,
            market_type=config.market_type,
            api_key=active_key,
            api_secret=active_sec,
            enabled=config.enable_user_data_ws,
            on_event=self._on_user_ws_event,
        )
        self.scanner = DynamicPairScanner(
            market_data=self.market_data,
            min_volume_usd=config.scanner_min_volume_usd,
            top_n=config.scanner_top_n,
        )
        self.last_scanner_result: dict[str, Any] | None = None
        self._last_auto_scan_ts: float = 0.0
        self._exchange_balance_cache: tuple[float, dict[str, Any]] | None = None
        self.telegram_bot = TelegramCommandBot(
            bot_token=config.effective_telegram_token(),
            allowed_chat_id=config.effective_telegram_chat_id(),
            enabled=config.enable_telegram_commands,
            engine=self,
        )

        self._cycle_lock = asyncio.Lock()
        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()
        self._watchdog_task: asyncio.Task[None] | None = None
        self._watchdog_stop = asyncio.Event()
        self._ws_down_since: float | None = None
        self._ws_alert_sent: bool = False
        self._stall_alert_sent: bool = False
        self.watchdog_restarts: int = 0
        self.last_watchdog_check_at: float = 0.0
        self.started_at: float = time.time()
        self.last_heartbeat_at: float = time.time()
        self.latest_scans: dict[str, dict[str, Any]] = {}
        self.latest_derivatives: dict[str, dict[str, Any]] = {}
        self.latest_orderbooks: dict[str, dict[str, Any]] = {}
        self.latest_correlations: dict[str, Any] = {}
        self._last_ohlcv_cache: dict[str, Any] = {}
        self.funnel_tracker = DecisionFunnelTracker()
        self.pipeline_tracker = PipelineStatusTracker()
        try:
            persisted_qt = self.db.get_quant_telemetry_state()
            self.funnel_tracker.load_state(persisted_qt.get("funnel"))
            self.pipeline_tracker.load_state(persisted_qt.get("pipeline"))
        except Exception:  # noqa: BLE001
            logger.debug("Skipping initial quant telemetry hydration", exc_info=True)
        self.last_prices: dict[str, float] = {}
        self.last_price_timestamps: dict[str, float] = {}
        self.stale_data_symbols: list[str] = []
        self.last_reconciliation: dict[str, Any] | None = None
        self.last_backup: dict[str, Any] | None = None
        self.last_cycle_at: str | None = None
        self.last_error: str | None = None

    def sync_components_from_config(self) -> None:
        """Apply updated BotConfig parameters to all sub-components."""
        self.market_data.exchange_id = self.config.exchange_id.lower().strip()
        self.model_manager.horizon_bars = self.config.horizon_bars
        self.model_manager.target_return_pct = self.config.target_return_pct
        self.model_manager.buy_prob_threshold = self.config.buy_prob_threshold
        self.model_manager.sell_prob_threshold = self.config.sell_prob_threshold
        self.model_manager.enable_ensemble_xgb = self.config.enable_ensemble_xgb
        self.model_manager.lgbm_weight = self.config.lgbm_weight
        self.model_manager.enable_regime_switching = self.config.enable_regime_switching
        self.model_manager.labeling_mode = self.config.labeling_mode
        self.model_manager.enable_alpha_features = self.config.enable_alpha_features
        self.model_manager.enable_prob_calibration = self.config.enable_prob_calibration
        self.model_manager.tp_atr_mult = self.config.atr_tp_mult
        self.model_manager.sl_atr_mult = self.config.atr_sl_mult
        self.drift_monitor.retrain_interval_days = self.config.retrain_interval_days
        self.drift_monitor.drift_accuracy_drop_pct = self.config.drift_accuracy_drop_pct
        self.drift_monitor.min_evaluated_predictions = self.config.drift_min_evaluated_predictions
        self.gemini_validator.reconfigure(
            api_key=self.config.effective_gemini_key(),
            model_name=self.config.gemini_model,
            enable_google_search=self.config.enable_google_search,
            cooldown_sec=self.config.validation_cooldown_sec,
            routing_strategy=self.config.ai_routing_strategy,
            provider_order=self.config.ai_provider_order_list,
            deepseek_api_key=self.config.effective_deepseek_key(),
            deepseek_model=self.config.deepseek_model,
            anthropic_api_key=self.config.effective_anthropic_key(),
            anthropic_model=self.config.anthropic_model,
            groq_api_key=self.config.effective_groq_key(),
            groq_model=self.config.groq_model,
            openrouter_api_key=self.config.effective_openrouter_key(),
            openrouter_model=self.config.openrouter_model,
            openai_api_key=self.config.effective_openai_key(),
            openai_model=self.config.openai_model,
            openai_base_url=self.config.openai_base_url,
        )
        self.notifier.reconfigure(
            telegram_bot_token=self.config.effective_telegram_token(),
            telegram_chat_id=self.config.effective_telegram_chat_id(),
            discord_webhook_url=self.config.effective_discord_webhook(),
            notify_on_trade=self.config.notify_on_trade,
            notify_on_veto=self.config.notify_on_veto,
            notify_on_risk_alert=self.config.notify_on_risk_alert,
            notify_daily_summary=self.config.notify_daily_summary,
        )
        self.broker.reconfigure(
            mode=self.config.execution_mode,
            testnet_exchange=self.config.testnet_exchange,
            api_key=self.config.effective_testnet_key(),
            api_secret=self.config.effective_testnet_secret(),
            fee_rate=self.config.fee_rate,
            live_trading_armed=self.config.live_trading_armed,
            live_exchange=self.config.live_exchange,
            live_api_key=self.config.effective_live_key(),
            live_api_secret=self.config.effective_live_secret(),
            live_max_order_usd=self.config.live_max_order_usd,
            live_max_total_exposure_usd=self.config.live_max_total_exposure_usd,
            order_type=self.config.order_type,
            enable_exchange_native_sl_tp=self.config.enable_exchange_native_sl_tp,
            max_spread_pct=self.config.max_spread_pct,
            market_type=self.config.market_type,
            futures_leverage=self.config.futures_leverage,
        )
        self.ws_stream.reconfigure(
            exchange_id=self.config.exchange_id,
            symbols=self.config.watchlist_symbols,
        )
        self.scanner.min_volume_usd = float(self.config.scanner_min_volume_usd)
        self.scanner.top_n = max(1, int(self.config.scanner_top_n))
        active_ex = (
            self.config.live_exchange
            if self.config.execution_mode == "EXCHANGE_LIVE"
            else self.config.testnet_exchange
        )
        active_key = (
            self.config.effective_live_key()
            if self.config.execution_mode == "EXCHANGE_LIVE"
            else self.config.effective_testnet_key()
        )
        active_sec = (
            self.config.effective_live_secret()
            if self.config.execution_mode == "EXCHANGE_LIVE"
            else self.config.effective_testnet_secret()
        )
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(
                self.user_ws_stream.reconfigure(
                    execution_mode=self.config.execution_mode,
                    exchange_id=active_ex,
                    market_type=self.config.market_type,
                    api_key=active_key,
                    api_secret=active_sec,
                    enabled=self.config.enable_user_data_ws,
                )
            )
            loop.create_task(
                self.telegram_bot.reconfigure(
                    bot_token=self.config.effective_telegram_token(),
                    allowed_chat_id=self.config.effective_telegram_chat_id(),
                    enabled=self.config.enable_telegram_commands and not self.market_data.offline_mode,
                )
            )
        except RuntimeError:
            pass

        self.risk_manager.params = RiskParams(
            risk_per_trade_pct=self.config.risk_per_trade_pct,
            max_position_pct=self.config.max_position_pct,
            max_open_positions=self.config.max_open_positions,
            atr_sl_mult=self.config.atr_sl_mult,
            atr_tp_mult=self.config.atr_tp_mult,
            enable_partial_tp=self.config.enable_partial_tp,
            partial_tp_ratio=self.config.partial_tp_ratio,
            atr_tp1_mult=self.config.atr_tp1_mult,
            move_sl_to_breakeven_on_tp1=self.config.move_sl_to_breakeven_on_tp1,
            trailing_stop_enabled=self.config.trailing_stop_enabled,
            trailing_stop_atr_mult=self.config.trailing_stop_atr_mult,
            max_daily_loss_pct=self.config.max_daily_loss_pct,
            max_total_drawdown_pct=self.config.max_total_drawdown_pct,
            fee_rate=self.config.fee_rate,
            slippage_rate=self.config.slippage_rate,
            market_type=self.config.market_type,
            enable_short_selling=self.config.enable_short_selling,
            leverage=self.config.futures_leverage,
            enable_correlation_guard=self.config.enable_correlation_guard,
            max_pair_correlation=self.config.max_pair_correlation,
            max_portfolio_heat_pct=self.config.max_portfolio_heat_pct,
            enable_ev_gate=self.config.enable_ev_gate,
            min_ev_edge_pct=self.config.min_ev_edge_pct,
            enable_kelly_sizing=self.config.enable_kelly_sizing,
            kelly_fraction=self.config.kelly_fraction,
        )

    async def start(self) -> dict[str, Any]:
        """Enable automated trading loop."""
        self.db.update_account_state(bot_running=True)
        if self._task is None or self._task.done():
            self._stop_event.clear()
            self._task = asyncio.create_task(self._background_loop(), name="paper-trading-loop")
        summary = await asyncio.to_thread(self.get_portfolio_summary, False)
        await self._broadcast("status", summary)
        return summary

    async def pause(self) -> dict[str, Any]:
        """Pause automated polling loop while preserving positions and history."""
        self.db.update_account_state(bot_running=False)
        self._stop_event.set()
        if self._task is not None and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self._task = None
        summary = await asyncio.to_thread(self.get_portfolio_summary, False)
        await self._broadcast("status", summary)
        return summary

    async def start_services(self) -> None:
        """Start real-time exchange WS streams and perform startup exchange reconciliation."""
        if not self.market_data.offline_mode:
            if self.config.enable_ws_market_stream:
                await self.ws_stream.start()
            if self.config.enable_user_data_ws:
                await self.user_ws_stream.start()
            if self.config.enable_telegram_commands and self.config.has_telegram:
                await self.telegram_bot.start()
            if self.broker.mode != "PAPER_LOCAL":
                await asyncio.to_thread(self.reconcile_exchange_sync)
        state = self.db.get_account_state()
        if state["bot_running"] and not self.market_data.offline_mode:
            await self.start()
        if not self.market_data.offline_mode and (
            self._watchdog_task is None or self._watchdog_task.done()
        ):
            self._watchdog_stop.clear()
            self._watchdog_task = asyncio.create_task(self._watchdog_loop(), name="octaviq-watchdog")

    async def shutdown(self) -> None:
        self._stop_event.set()
        self._watchdog_stop.set()
        if self._watchdog_task is not None and not self._watchdog_task.done():
            self._watchdog_task.cancel()
            try:
                await self._watchdog_task
            except asyncio.CancelledError:
                pass
        self._watchdog_task = None
        if self._task is not None and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self._task = None
        await self.ws_stream.stop()
        await self.user_ws_stream.stop()
        await self.telegram_bot.stop()

    async def run_watchdog_check_once(self) -> dict[str, Any]:
        """Verify 24x7 loop health, WS connectivity, and Telegram polling; auto-recover if dead."""
        now = time.time()
        self.last_watchdog_check_at = now
        actions: list[str] = []
        state = self.db.get_account_state()
        bot_running = bool(state.get("bot_running"))

        if bot_running and (self._task is None or self._task.done()):
            self._stop_event.clear()
            self._task = asyncio.create_task(self._background_loop(), name="paper-trading-loop")
            self.watchdog_restarts += 1
            actions.append("loop_restarted")
            await asyncio.to_thread(
                self.notifier.notify_risk_or_drift,
                title="WATCHDOG AUTO-RESTART · Trading Loop",
                message=(
                    f"Loop trading terdeteksi mati saat bot_running=True dan berhasil dinyalakan ulang "
                    f"(restart ke-{self.watchdog_restarts})."
                ),
                level="warning",
            )

        if self.config.enable_ws_market_stream:
            if self.ws_stream.connected:
                self._ws_down_since = None
                self._ws_alert_sent = False
            else:
                if self._ws_down_since is None:
                    self._ws_down_since = now
                down_sec = now - self._ws_down_since
                if down_sec >= 300.0 and not self._ws_alert_sent:
                    self._ws_alert_sent = True
                    actions.append("ws_down_alert")
                    await asyncio.to_thread(
                        self.notifier.notify_risk_or_drift,
                        title="WATCHDOG ALERT · Market WS Terputus > 5m",
                        message=(
                            f"Public Market WS ({self.config.exchange_id.upper()}) terputus selama "
                            f"{int(down_sec)} detik. Fallback polling OHLCV masih berjalan."
                        ),
                        level="warning",
                    )

        stall_limit = max(300.0, float(self.config.poll_interval_seconds) * 4.0)
        hb_age = now - self.last_heartbeat_at
        if bot_running and hb_age > stall_limit:
            if not self._stall_alert_sent:
                self._stall_alert_sent = True
                actions.append("heartbeat_stall_alert")
                await asyncio.to_thread(
                    self.notifier.notify_risk_or_drift,
                    title="WATCHDOG ALERT · Heartbeat Stalled",
                    message=f"Loop trading tidak memperbarui heartbeat selama {int(hb_age)} detik.",
                    level="warning",
                )
        else:
            self._stall_alert_sent = False

        if self.config.enable_telegram_commands and self.config.has_telegram and not self.telegram_bot.running:
            await self.telegram_bot.start()
            actions.append("telegram_restarted")

        return {
            "checked_at": now,
            "actions": actions,
            "restarts": self.watchdog_restarts,
            "ws_down_sec": int(now - self._ws_down_since) if self._ws_down_since else 0,
        }

    async def _watchdog_loop(self) -> None:
        logger.info("24x7 Watchdog monitor started (interval=60s)")
        while not self._watchdog_stop.is_set():
            try:
                await asyncio.wait_for(self._watchdog_stop.wait(), timeout=60.0)
                break
            except asyncio.TimeoutError:
                pass
            try:
                await self.run_watchdog_check_once()
            except Exception as exc:  # noqa: BLE001
                logger.warning("Watchdog check failed: %s", exc)

    async def _on_user_ws_event(self, event: UserExecutionEvent) -> None:
        """React immediately to Private Exchange User Data WS fills and balance events."""
        await self._broadcast(
            "user_execution",
            {
                "event_type": event.event_type,
                "exchange": event.exchange,
                "symbol": event.symbol,
                "side": event.side,
                "status": event.status,
                "avg_price": event.avg_price,
                "filled_qty": event.filled_qty,
                "usdt_free": event.usdt_free,
            },
        )
        if event.event_type == "ORDER_UPDATE" and event.symbol:
            async with self._cycle_lock:
                # 1. Check resting Limit GTC open orders before checking active positions
                matched_open = None
                if event.order_id:
                    matched_open = self.db.get_open_order_by_exchange_id(event.order_id)
                if matched_open is None and event.client_order_id:
                    matched_open = self.db.get_open_order_by_client_id(event.client_order_id)

                if matched_open is not None and str(matched_open.get("status", "")).upper() == "OPEN":
                    if event.status == "FILLED":
                        fill_px = float(event.avg_price or matched_open["limit_price"])
                        fill_qty = float(event.filled_qty or matched_open["qty"])
                        fill_fee = float(event.fee) if event.fee and event.fee > 0 else None
                        promoted = await asyncio.to_thread(
                            self.promote_filled_open_order_sync,
                            matched_open,
                            fill_px,
                            fill_qty,
                            fill_fee,
                            event.order_id,
                        )
                        if promoted is not None:
                            await self._broadcast("open_order_filled", promoted)
                            await self._broadcast("position_opened", promoted)
                        return
                    if event.status in ("CANCELED", "REJECTED", "EXPIRED"):
                        canceled = await asyncio.to_thread(
                            self._finalize_canceled_open_order_sync,
                            matched_open,
                            event.status,
                        )
                        if canceled is not None:
                            await self._broadcast("open_order_canceled", canceled)
                        return

                # 2. Check active position closing fills (SL / TP / manual exchange close)
                if event.status == "FILLED":
                    fresh_pos = self.db.get_position(event.symbol)
                    if fresh_pos is None:
                        return
                    pos_side_hint = str(fresh_pos.get("side", "LONG")).upper()
                    is_closing_fill = (pos_side_hint == "LONG" and event.side == "SELL") or (
                        pos_side_hint == "SHORT" and event.side == "BUY"
                    )
                    if is_closing_fill and event.avg_price > 0 and event.filled_qty >= float(fresh_pos["qty"]) * 0.98:
                        reason = (
                            "STOP_LOSS_EXCHANGE_WS"
                            if "STOP" in str(event.order_type or "").upper()
                            else "EXCHANGE_USER_WS_FILL"
                        )
                        trade_info = await asyncio.to_thread(
                            self._close_position_sync,
                            fresh_pos,
                            float(event.avg_price),
                            reason,
                            None,
                            True,
                            event.order_id,
                        )
                        await self._broadcast("position_closed", {"symbol": event.symbol, "trade": trade_info})

    async def _on_ws_orderbook(self, symbol: str, ob_snap: dict[str, Any]) -> None:
        self.latest_orderbooks[symbol] = ob_snap
        await self._broadcast("orderbook_update", ob_snap)

    async def _on_ws_trade(self, symbol: str, trade_item: dict[str, Any]) -> None:
        await self._broadcast("market_trade", trade_item)

    async def _on_ws_price_tick(
        self, symbol: str, price: float, change_24h_pct: float | None, ts: float
    ) -> None:
        """Receive sub-second exchange WS price ticks, broadcast to UI, and guard SL/TP."""
        self.last_prices[symbol] = price
        self.last_price_timestamps[symbol] = ts
        self.last_heartbeat_at = ts
        stats = self.ws_stream.get_ticker_stats(symbol) or {}

        await self._broadcast(
            "price_tick",
            {
                "symbol": symbol,
                "price": round(price, 6),
                "change_24h_pct": round(change_24h_pct, 2) if change_24h_pct is not None else None,
                "high_24h": stats.get("high_24h"),
                "low_24h": stats.get("low_24h"),
                "volume_24h_usd": stats.get("volume_24h_usd"),
            },
        )

        # Lightweight price alert evaluation (never delayed by cycle lock)
        await self._evaluate_ws_price_alerts(symbol, price)

        # Sub-second SL / TP watch and Paper Limit GTC fill watch without blocking ticks
        if self._cycle_lock.locked():
            return

        paper_gtc_orders = [
            o
            for o in self.db.get_open_orders(status="OPEN", symbol=symbol)
            if str(o.get("broker_mode") or "PAPER_LOCAL") == "PAPER_LOCAL"
        ]
        for ord_row in paper_gtc_orders:
            ord_side = str(ord_row.get("side", "LONG")).upper()
            lim_px = float(ord_row.get("limit_price") or 0.0)
            if lim_px <= 0:
                continue
            gtc_hit = (price >= lim_px) if ord_side == "SHORT" else (price <= lim_px)
            if gtc_hit:
                async with self._cycle_lock:
                    fresh_ord = self.db.get_open_order_by_client_id(str(ord_row["client_order_id"]))
                    if fresh_ord and str(fresh_ord.get("status", "")).upper() == "OPEN":
                        promoted = await asyncio.to_thread(
                            self.promote_filled_open_order_sync,
                            fresh_ord,
                            lim_px,
                            float(fresh_ord["qty"]),
                            None,
                            "",
                        )
                        if promoted is not None:
                            await self._broadcast("open_order_filled", promoted)
                            await self._broadcast("position_opened", promoted)

        pos = self.db.get_position(symbol)
        if pos is None:
            return
        pos_side = str(pos.get("side", "LONG")).upper()
        sl = float(pos["stop_loss"])
        tp = float(pos["take_profit"])
        hit_sl = (price >= sl) if pos_side == "SHORT" else (price <= sl)
        hit_tp = (price <= tp) if pos_side == "SHORT" else (price >= tp)
        if hit_sl or hit_tp:
            async with self._cycle_lock:
                fresh_pos = self.db.get_position(symbol)
                if fresh_pos is None:
                    return
                fresh_side = str(fresh_pos.get("side", "LONG")).upper()
                f_sl = float(fresh_pos["stop_loss"])
                f_tp = float(fresh_pos["take_profit"])
                f_hit_sl = (price >= f_sl) if fresh_side == "SHORT" else (price <= f_sl)
                f_hit_tp = (price <= f_tp) if fresh_side == "SHORT" else (price >= f_tp)
                if f_hit_sl:
                    trade_info = await asyncio.to_thread(
                        self._close_position_sync, fresh_pos, price, "STOP_LOSS_WS"
                    )
                    await self._broadcast("position_closed", {"symbol": symbol, "trade": trade_info})
                elif f_hit_tp:
                    trade_info = await asyncio.to_thread(
                        self._close_position_sync, fresh_pos, price, "TAKE_PROFIT_WS"
                    )
                    await self._broadcast("position_closed", {"symbol": symbol, "trade": trade_info})

    def _check_data_freshness(self, symbol: str, df: Any, timeframe: str) -> tuple[bool, str]:
        """Block new entries if market data is stale beyond max_data_staleness_sec."""
        if self.market_data.offline_mode:
            return True, "OK"
        spec = resolve_instrument(symbol)
        now = time.time()
        last_tick = self.last_price_timestamps.get(symbol, 0.0)
        if last_tick > 0 and (now - last_tick) <= self.config.max_data_staleness_sec:
            return True, "OK"
        if df is not None and not df.empty and "timestamp" in df.columns:
            last_bar_sec = float(df["timestamp"].iloc[-1]) / 1000.0
            step_sec = TIMEFRAME_MS.get(timeframe, 3_600_000) / 1000.0
            age_sec = now - last_bar_sec
            if not spec.is_24_7 and not is_market_open_utc(spec):
                # Allow non-24/7 markets (equities, ETF, FX, commodities) during off-hours / weekends
                if age_sec <= 5 * 86400:
                    return True, "OK (pasar tutup)"
            if age_sec <= (step_sec + self.config.max_data_staleness_sec):
                return True, "OK"
            return False, f"Data {symbol} usang ({int(age_sec)}s > batas {int(step_sec + self.config.max_data_staleness_sec)}s)."
        return False, f"Data pasar {symbol} tidak tersedia."

    def _fx_rate(self, symbol: str) -> float:
        try:
            return float(self.market_data.get_quote_to_usd(symbol))
        except Exception:  # noqa: BLE001
            return 1.0

    def _position_fx_rate(self, pos: dict[str, Any]) -> float:
        spec = resolve_instrument(str(pos.get("symbol", "")))
        if spec.quote_currency in ("USD", "USDT", "USDC", "FDUSD", "BUSD"):
            return 1.0
        qty = float(pos.get("qty", 0.0) or 0.0)
        entry = float(pos.get("entry_price", 0.0) or 0.0)
        lev = max(1, int(pos.get("leverage", 1) or 1))
        margin = float(pos.get("margin_used", 0.0) or 0.0)
        if margin > 0 and qty > 0 and entry > 0:
            return max(1e-9, (margin * lev) / (qty * entry))
        return self._fx_rate(spec.symbol)

    @staticmethod
    def _check_loss_cooldown(state: dict[str, Any]) -> tuple[bool, str]:
        """Return (can_trade, message) based on consecutive-loss lockout timestamp."""
        until_str = str(state.get("loss_cooldown_until") or "").strip()
        if not until_str:
            return True, "OK"
        try:
            until_dt = datetime.fromisoformat(until_str)
            if until_dt.tzinfo is None:
                until_dt = until_dt.replace(tzinfo=timezone.utc)
            now_dt = datetime.now(timezone.utc)
            if now_dt < until_dt:
                rem_min = max(1, int((until_dt - now_dt).total_seconds() // 60))
                return False, f"Cooldown kerugian beruntun aktif ({rem_min} menit tersisa)."
        except ValueError:
            pass
        return True, "OK"

    def _record_trade_outcome_streak(self, realized_pnl: float) -> None:
        state = self.db.get_account_state()
        if realized_pnl < 0:
            streak = int(state.get("consecutive_losses", 0)) + 1
            cooldown_until = str(state.get("loss_cooldown_until") or "")
            if streak >= self.config.max_consecutive_losses:
                until_dt = datetime.now(timezone.utc) + timedelta(minutes=self.config.loss_cooldown_minutes)
                cooldown_until = until_dt.replace(microsecond=0).isoformat()
                self.notifier.notify_risk_or_drift(
                    title=f"LOSS COOLDOWN AKTIF ({streak}x LOSS BERUNTUN)",
                    message=(
                        f"Entry baru dijeda otomatis selama {self.config.loss_cooldown_minutes} menit "
                        f"hingga {cooldown_until} UTC untuk mencegah overtrading."
                    ),
                    level="warning",
                )
            self.db.update_account_state(consecutive_losses=streak, loss_cooldown_until=cooldown_until)
        else:
            if int(state.get("consecutive_losses", 0)) > 0 or state.get("loss_cooldown_until"):
                self.db.update_account_state(consecutive_losses=0, loss_cooldown_until="")

    def reconcile_exchange_sync(self) -> dict[str, Any]:
        """Reconcile SQLite positions/cash with live exchange balances & open orders."""
        state = self.db.get_account_state()
        open_positions = self.db.get_positions()
        report = self.broker.reconcile_portfolio(open_positions, state["cash"])

        # Auto-reconcile positions that were closed externally on the exchange (e.g. native SL/TP hit offline)
        if report.closed_externally and self.broker.mode != "PAPER_LOCAL":
            pos_by_sym = {p["symbol"]: p for p in open_positions}
            for ext in list(report.closed_externally):
                sym = str(ext.get("symbol") or "").upper()
                p = pos_by_sym.get(sym)
                if p is None:
                    continue
                try:
                    exit_px = float(self.market_data.fetch_ticker_price(sym))
                except Exception:  # noqa: BLE001
                    exit_px = float(self.last_prices.get(sym, p["entry_price"]))
                if exit_px <= 0.0:
                    exit_px = float(p["entry_price"])
                try:
                    self._close_position_sync(
                        p,
                        raw_exit_price=exit_px,
                        reason="EXCHANGE_EXTERNAL_CLOSE",
                        skip_broker_exec=True,
                    )
                    logger.info("Reconciled external exchange close for %s @ %.4f", sym, exit_px)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Failed reconciling external close for %s: %s", sym, exc)

        # Auto-rearm missing exchange-native SL orders on open positions
        if report.missing_sl_symbols and self.broker.mode != "PAPER_LOCAL":
            pos_by_sym = {p["symbol"]: p for p in open_positions}
            for sym in list(report.missing_sl_symbols):
                p = pos_by_sym.get(sym)
                if p and float(p.get("stop_loss", 0.0)) > 0:
                    p_side = str(p.get("side", "LONG")).upper()
                    prot = self.broker.place_protective_orders(
                        sym, float(p["qty"]), float(p["stop_loss"]), pos_side=p_side
                    )
                    if prot.get("sl_order_id"):
                        self.db.upsert_position(
                            symbol=sym,
                            qty=p["qty"],
                            entry_price=p["entry_price"],
                            stop_loss=p["stop_loss"],
                            take_profit=p["take_profit"],
                            highest_price=p["highest_price"],
                            atr_at_entry=p["atr_at_entry"],
                            opened_at=p["opened_at"],
                            ai_log_id=p.get("ai_log_id"),
                            notes=p.get("notes", ""),
                            broker_mode=p.get("broker_mode", self.broker.mode),
                            exchange_order_id=p.get("exchange_order_id", ""),
                            tp1_price=float(p.get("tp1_price", 0.0) or 0.0),
                            tp1_hit=bool(p.get("tp1_hit", False)),
                            initial_qty=float(p.get("initial_qty") or p["qty"]),
                            sl_order_id=prot["sl_order_id"],
                            tp_order_id=p.get("tp_order_id", ""),
                            client_order_id=p.get("client_order_id", ""),
                            side=p_side,
                            leverage=int(p.get("leverage", 1) or 1),
                            margin_used=float(p.get("margin_used", 0.0) or 0.0),
                            liquidation_price=float(p.get("liquidation_price", 0.0) or 0.0),
                            strategy_id=str(p.get("strategy_id") or "TREND_RIDER"),
                            **self._pos_exec_meta(p),
                        )

        # Reconcile any resting Limit GTC orders on exchange (REST fallback for missed User WS events)
        if self.broker.mode != "PAPER_LOCAL":
            for open_ord in self.db.get_open_orders(status="OPEN"):
                if str(open_ord.get("broker_mode") or "") != self.broker.mode:
                    continue
                st = self.broker.fetch_order_status(
                    str(open_ord["symbol"]),
                    exchange_order_id=str(open_ord.get("exchange_order_id") or ""),
                    client_order_id=str(open_ord["client_order_id"]),
                )
                if st is None:
                    continue
                if st["status"] == "FILLED":
                    self.promote_filled_open_order_sync(
                        open_ord,
                        fill_price=float(st.get("avg_price") or open_ord["limit_price"]),
                        filled_qty=float(st.get("filled_qty") or open_ord["qty"]),
                        fill_fee=float(st["fee"]) if float(st.get("fee") or 0.0) > 0 else None,
                        exchange_order_id=str(st.get("exchange_order_id") or ""),
                    )
                elif st["status"] == "CANCELED":
                    self._finalize_canceled_open_order_sync(open_ord, "CANCELED")

        rep_dict = report.to_dict()
        self.last_reconciliation = rep_dict
        if report.discrepancies:
            self.notifier.notify_risk_or_drift(
                title=f"EXCHANGE RECONCILIATION ALERT ({self.broker.mode})",
                message="; ".join(report.discrepancies[:4]),
                level="warning",
            )
        return rep_dict

    def run_backup_sync(self) -> dict[str, Any]:
        """Run crash-consistent SQLite hot backup and prune older archives."""
        res = backup_sqlite_database(
            db_path=self.config.db_path,
            backups_dir=self.config.backups_dir,
            keep_count=self.config.backup_keep_count,
        )
        self.last_backup = res
        return res

    def get_live_readiness_report(self) -> dict[str, Any]:
        """Objective 6-point pre-live production readiness gate from Testnet soak-testing & ops health."""
        trades = self.db.get_trades(limit=500)
        testnet_trades = [t for t in trades if str(t.get("broker_mode") or "") == "EXCHANGE_TESTNET"]
        tn_count = len(testnet_trades)
        tn_wins = sum(float(t.get("realized_pnl") or 0.0) for t in testnet_trades if float(t.get("realized_pnl") or 0.0) > 0)
        tn_losses = abs(sum(float(t.get("realized_pnl") or 0.0) for t in testnet_trades if float(t.get("realized_pnl") or 0.0) <= 0))
        tn_pf = (tn_wins / tn_losses) if tn_losses > 0 else (tn_wins if tn_wins > 0 else 0.0)

        uws = self.user_ws_stream.status_dict()
        uws_ok = bool(uws.get("connected"))
        recon_ok = bool(self.last_reconciliation and self.last_reconciliation.get("synced"))

        # Check both Python .db and cron-gzipped .db.gz backups
        backup_files = (
            list(self.config.backups_dir.glob("trading_bot_*.db*"))
            if self.config.backups_dir.exists()
            else []
        )
        latest_backup_age_h: float | None = None
        if backup_files:
            newest_mtime = max(f.stat().st_mtime for f in backup_files)
            latest_backup_age_h = max(0.0, (time.time() - newest_mtime) / 3600.0)
        elif self.last_backup:
            latest_backup_age_h = 0.0
        backup_ok = latest_backup_age_h is not None and latest_backup_age_h <= 36.0
        sl_ok = bool(self.broker.enable_exchange_native_sl_tp)

        checks = [
            {
                "id": "testnet_trades",
                "label": "Closed Testnet Trades (>= 20)",
                "passed": tn_count >= 20,
                "value": f"{tn_count}/20 trades",
            },
            {
                "id": "testnet_pf",
                "label": "Testnet Profit Factor (>= 1.0, min 5 trades)",
                "passed": tn_count >= 5 and tn_pf >= 1.0,
                "value": f"PF {tn_pf:.2f}" if tn_count > 0 else "Belum ada trade",
            },
            {
                "id": "user_ws",
                "label": "Private User Data WS Connected",
                "passed": uws_ok,
                "value": "CONNECTED" if uws_ok else str(uws.get("status") or "OFF"),
            },
            {
                "id": "reconcile_clean",
                "label": "Zero Exchange Reconcile Drift",
                "passed": recon_ok,
                "value": "SYNCED" if recon_ok else ("DRIFT" if self.last_reconciliation else "Belum dicek"),
            },
            {
                "id": "daily_backup",
                "label": "Daily SQLite Backup (< 36h)",
                "passed": backup_ok,
                "value": f"{latest_backup_age_h:.1f}j lalu" if latest_backup_age_h is not None else "Belum ada",
            },
            {
                "id": "native_sl",
                "label": "Exchange-Native Stop-Loss Armed",
                "passed": sl_ok,
                "value": "ARMED" if sl_ok else "DISABLED",
            },
        ]
        passed_count = sum(1 for c in checks if c["passed"])
        return {
            "passed_count": passed_count,
            "total_count": len(checks),
            "score_pct": round((passed_count / len(checks)) * 100.0, 1),
            "ready_for_live": passed_count == len(checks),
            "testnet_closed_trades": tn_count,
            "testnet_profit_factor": round(tn_pf, 3),
            "checks": checks,
        }

    def get_ops_health(self) -> dict[str, Any]:
        """Return detailed production operational health & telemetry."""
        now = time.time()
        state = self.db.get_account_state()
        db_size_kb = (
            round(self.config.db_path.stat().st_size / 1024.0, 1)
            if self.config.db_path.exists()
            else 0.0
        )
        return {
            "status": "ok",
            "version": "7.3",
            "terminal_version": "8.4",
            "uptime_sec": int(now - self.started_at),
            "heartbeat_age_sec": round(now - self.last_heartbeat_at, 1),
            "last_cycle_at": self.last_cycle_at,
            "execution_mode": self.broker.mode,
            "market_type": self.config.market_type,
            "enable_short_selling": self.config.enable_short_selling,
            "futures_leverage": self.config.futures_leverage,
            "labeling_mode": self.config.labeling_mode,
            "enable_alpha_features": self.config.enable_alpha_features,
            "enable_prob_calibration": self.config.enable_prob_calibration,
            "live_trading_armed": self.broker.live_trading_armed,
            "order_type": self.broker.order_type,
            "exchange_native_sl_tp": self.broker.enable_exchange_native_sl_tp,
            "enable_auto_scanner": self.config.enable_auto_scanner,
            "enable_correlation_guard": self.config.enable_correlation_guard,
            "max_pair_correlation": self.config.max_pair_correlation,
            "telegram_bot": self.telegram_bot.status_dict(),
            "ai_providers": self.gemini_validator.get_providers_status(),
            "last_scanner": self.last_scanner_result,
            "ws_stream": self.ws_stream.status_dict(),
            "user_ws_stream": self.user_ws_stream.status_dict(),
            "stale_data_symbols": list(self.stale_data_symbols),
            "consecutive_losses": int(state.get("consecutive_losses", 0)),
            "loss_cooldown_until": str(state.get("loss_cooldown_until") or ""),
            "last_reconciliation": self.last_reconciliation,
            "db_size_kb": db_size_kb,
            "last_backup": self.last_backup,
            "backups": list_backups(self.config.backups_dir)[:10],
            "watchdog": {
                "active": bool(self._watchdog_task is not None and not self._watchdog_task.done()),
                "restarts": self.watchdog_restarts,
                "ws_down_sec": int(now - self._ws_down_since) if self._ws_down_since else 0,
                "last_check_age_sec": (
                    round(now - self.last_watchdog_check_at, 1) if self.last_watchdog_check_at > 0 else None
                ),
            },
            "readiness": self.get_live_readiness_report(),
            "last_error": self.last_error,
        }

    async def _background_loop(self) -> None:
        logger.info("Trading background loop started (interval=%ss)", self.config.poll_interval_seconds)
        while not self._stop_event.is_set():
            state = self.db.get_account_state()
            if not state["bot_running"]:
                break
            try:
                await self.run_cycle(log_neutral=False)
            except Exception as exc:  # noqa: BLE001
                self.last_error = str(exc)
                logger.exception("Error during trading cycle: %s", exc)
            try:
                await asyncio.wait_for(
                    self._stop_event.wait(), timeout=float(self.config.poll_interval_seconds)
                )
            except asyncio.TimeoutError:
                continue

    async def run_cycle(
        self,
        symbols: list[str] | None = None,
        log_neutral: bool = True,
        force_ai: bool = False,
    ) -> dict[str, Any]:
        """Execute a full scan -> Derivatives -> Drift/Retrain -> Ensemble -> Gemini -> Risk -> Broker cycle."""
        target_syms = list(symbols or self.config.watchlist_symbols)
        async with self._cycle_lock:
            await self._broadcast(
                "bot_activity",
                {
                    "stage": "SCANNING",
                    "symbols": target_syms,
                    "message": f"Memindai {len(target_syms)} instrumen (Alpha 46F + Gemini AI)...",
                },
            )
            result = await asyncio.to_thread(
                self._run_cycle_sync,
                target_syms,
                log_neutral,
                force_ai,
            )
            await self._broadcast("cycle_complete", result)
            return result

    def _fetch_enriched_ohlcv(self, symbol: str, timeframe: str, limit: int) -> Any:
        df = self.market_data.fetch_ohlcv(symbol, timeframe=timeframe, limit=limit, use_cache=True)
        enriched = self.derivatives_service.enrich_ohlcv(
            df,
            symbol=symbol,
            timeframe=timeframe,
            enabled=self.config.enable_derivatives_features,
        )
        spec = resolve_instrument(symbol)
        if self.config.enable_alpha_features and spec.asset_class == "crypto" and spec.symbol != "BTC/USDT":
            try:
                btc_df = self.market_data.fetch_ohlcv("BTC/USDT", timeframe=timeframe, limit=limit, use_cache=True)
                enriched = merge_btc_context_causal(enriched, btc_df)
            except Exception as exc:  # noqa: BLE001
                logger.debug("BTC context merge skipped for %s: %s", symbol, exc)
        return enriched

    def retrain_symbol_sync(
        self,
        symbol: str,
        timeframe: str | None = None,
        bars: int | None = None,
        trigger_reason: str = "MANUAL",
    ) -> dict[str, Any]:
        """Train/retrain ensemble model for a symbol and record history in SQLite."""
        sym = normalize_instrument_symbol(symbol)
        tf = timeframe or self.config.timeframe
        limit = bars or self.config.history_bars
        df = self._fetch_enriched_ohlcv(sym, tf, limit)
        wf = self.model_manager.train_walk_forward(sym, tf, df, n_splits=5, save=True)
        self.db.archive_evaluated_predictions(sym, tf)
        m = wf.metrics
        self.db.insert_model_history(
            symbol=sym,
            timeframe=tf,
            trigger_reason=trigger_reason,
            oos_roc_auc=m.get("oos_roc_auc", 0.5),
            lgbm_auc=m.get("lgbm_oos_roc_auc", 0.5),
            xgb_auc=m.get("xgb_oos_roc_auc", 0.5),
            oos_accuracy=m.get("oos_accuracy", 0.5),
            samples=m.get("usable_samples", 0),
            notes=m.get("model_type", "Ensemble"),
        )
        if trigger_reason in ("DRIFT", "SCHEDULED"):
            self.notifier.notify_risk_or_drift(
                title=f"AUTO-RETRAIN SELESAI · {sym} ({trigger_reason})",
                message=f"Model {sym} ({tf}) dilatih ulang otomatis karena {trigger_reason}.",
                level="info",
                fields=[
                    ("Ensemble OOS AUC", f"{m.get('oos_roc_auc', 0):.3f}"),
                    ("LGBM / XGB AUC", f"{m.get('lgbm_oos_roc_auc', 0):.3f} / {m.get('xgb_oos_roc_auc', 0):.3f}"),
                    ("OOS Accuracy", f"{m.get('oos_accuracy', 0):.1%}"),
                ],
            )
        return {
            "symbol": wf.symbol,
            "timeframe": wf.timeframe,
            "trigger_reason": trigger_reason,
            "metrics": wf.metrics,
            "top_features": wf.top_features,
            "model_file": wf.model_path.name if wf.model_path else None,
        }

    def get_drift_overview(self) -> dict[str, Any]:
        """Return drift assessment for every watchlist symbol plus retraining history."""
        tf = self.config.timeframe
        items: list[dict[str, Any]] = []
        for sym in self.config.watchlist_symbols:
            bundle = self.model_manager.load_bundle(sym, tf)
            metrics = bundle.get("metrics") if bundle else None
            assessment = self.drift_monitor.assess_health(sym, tf, metrics)
            items.append(assessment.to_dict())
        return {
            "timeframe": tf,
            "auto_retrain_enabled": self.config.auto_retrain_enabled,
            "retrain_interval_days": self.config.retrain_interval_days,
            "drift_accuracy_drop_pct": self.config.drift_accuracy_drop_pct,
            "symbols": items,
            "history": self.db.get_model_history(limit=30),
        }

    def run_scanner_sync(
        self,
        top_n: int | None = None,
        min_volume_usd: float | None = None,
        apply_watchlist: bool = False,
        injected_tickers: dict[str, dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Scan liquid pairs and optionally rotate watchlist safely without dropping open positions."""
        res = self.scanner.scan(
            top_n=top_n or self.config.scanner_top_n,
            min_volume_usd=min_volume_usd or self.config.scanner_min_volume_usd,
            injected_tickers=injected_tickers,
        )
        applied_watchlist: list[str] | None = None
        if apply_watchlist and res.get("recommended_watchlist"):
            open_syms = [p["symbol"] for p in self.db.get_positions()]
            merged = DynamicPairScanner.merge_watchlist_safely(
                recommended=res["recommended_watchlist"],
                open_position_symbols=open_syms,
                max_size=max(len(res["recommended_watchlist"]), 4),
            )
            self.config.watchlist = ",".join(merged)
            self.db.set_runtime_settings({"watchlist": merged})
            self.ws_stream.reconfigure(
                exchange_id=self.config.exchange_id,
                symbols=merged,
            )
            applied_watchlist = merged
        res["applied_watchlist"] = applied_watchlist or self.config.watchlist_symbols
        res["watchlist_applied"] = bool(applied_watchlist)
        self.last_scanner_result = res
        self._last_auto_scan_ts = time.time()
        return res

    def _run_cycle_sync(
        self,
        symbols: list[str],
        log_neutral: bool,
        force_ai: bool,
    ) -> dict[str, Any]:
        self.last_error = None
        timeframe = self.config.timeframe
        events: list[dict[str, Any]] = []
        self.funnel_tracker.begin_cycle()

        all_crypto_watchlist = all(resolve_instrument(s).provider == "ccxt" for s in symbols)
        if (
            self.config.enable_auto_scanner
            and all_crypto_watchlist
            and (time.time() - self._last_auto_scan_ts) >= float(self.config.scanner_refresh_minutes) * 60.0
        ):
            try:
                scan_res = self.run_scanner_sync(apply_watchlist=True)
                if scan_res.get("applied_watchlist"):
                    symbols = list(scan_res["applied_watchlist"])
                    events.append({"symbol": "SCANNER", "action": "WATCHLIST_ROTATED", "watchlist": symbols})
            except Exception as exc:  # noqa: BLE001
                logger.warning("Auto-scanner cycle rotation skipped: %s", exc)

        open_positions = self.db.get_positions()
        all_symbols = list(dict.fromkeys([p["symbol"] for p in open_positions] + [s.upper() for s in symbols]))
        ohlcv_by_symbol: dict[str, Any] = {}

        for sym in all_symbols:
            try:
                df = self._fetch_enriched_ohlcv(sym, timeframe, self.config.history_bars)
                ohlcv_by_symbol[sym] = df
                self._last_ohlcv_cache[sym] = df
                live_price = self.market_data.fetch_ticker_price(sym)
                self.last_prices[sym] = live_price
                self.last_price_timestamps[sym] = time.time()
                self.latest_derivatives[sym] = self.derivatives_service.fetch_live_snapshot(sym, timeframe)
                try:
                    self.latest_orderbooks[sym] = self.market_data.fetch_order_book(sym, depth=10)
                except Exception as ob_exc:  # noqa: BLE001
                    logger.debug("Order book fetch skipped for %s: %s", sym, ob_exc)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Failed refreshing market data for %s: %s", sym, exc)
                if sym in ohlcv_by_symbol:
                    self.last_prices[sym] = float(ohlcv_by_symbol[sym]["close"].iloc[-1])

        self.latest_correlations = compute_watchlist_correlation_matrix(
            ohlcv_by_symbol, warn_threshold=self.config.max_pair_correlation
        )
        self.pipeline_tracker.update(
            "SCANNER",
            "OK",
            symbols[0].upper() if symbols else "--",
            f"{len(symbols)} pair dipindai ({timeframe})",
        )

        self.last_heartbeat_at = time.time()
        self.stale_data_symbols = []
        for sym in [s.upper() for s in symbols]:
            fresh_ok, _ = self._check_data_freshness(sym, ohlcv_by_symbol.get(sym), timeframe)
            if not fresh_ok:
                self.stale_data_symbols.append(sym)

        # Day rollover check, daily summary notification & automatic online SQLite backup
        state = self.db.get_account_state()
        today = utc_today_str()
        current_equity = self._compute_equity(state["cash"], open_positions)
        if state["day_start_date"] != today:
            if state.get("last_daily_summary_date") != today and self.config.notify_daily_summary:
                self.notifier.notify_daily_report(self.get_portfolio_summary(refresh_prices=False))
            if self.config.auto_backup_enabled and not self.market_data.offline_mode:
                try:
                    self.run_backup_sync()
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Daily auto-backup failed: %s", exc)
            state = self.db.update_account_state(
                day_start_equity=current_equity,
                day_start_date=today,
                last_daily_summary_date=today,
            )

        # Step 1: Check SL -> Partial TP1 (+Break-Even SL) -> TP2 / Trailing Stops on open positions
        for pos in list(open_positions):
            sym = pos["symbol"]
            pos_side = str(pos.get("side", "LONG")).upper()
            pos_lev = max(1, int(pos.get("leverage", 1) or 1))
            pos_margin = float(pos.get("margin_used", 0.0) or 0.0)
            pos_liq = float(pos.get("liquidation_price", 0.0) or 0.0)
            price = self.last_prices.get(sym, pos["entry_price"])
            df = ohlcv_by_symbol.get(sym)
            bar_low = price
            bar_high = price
            latest_atr = pos["atr_at_entry"]
            if df is not None and not df.empty:
                last_bar = df.iloc[-1]
                bar_ts_ms = int(last_bar["timestamp"])
                use_bar_range = True
                opened_raw = str(pos.get("opened_at") or "").strip()
                if opened_raw:
                    try:
                        opened_dt = datetime.fromisoformat(opened_raw.replace("Z", "+00:00"))
                        if opened_dt.tzinfo is None:
                            opened_dt = opened_dt.replace(tzinfo=timezone.utc)
                        if int(opened_dt.timestamp() * 1000) > bar_ts_ms:
                            # Position opened inside this candle -> never trigger on pre-entry wicks
                            use_bar_range = False
                    except ValueError:
                        pass
                if use_bar_range:
                    bar_low = min(price, float(last_bar["low"]))
                    bar_high = max(price, float(last_bar["high"]))

            sl_hit = (bar_high >= pos["stop_loss"]) if pos_side == "SHORT" else (bar_low <= pos["stop_loss"])
            if sl_hit:
                trade_info = self._close_position_sync(pos, pos["stop_loss"], "STOP_LOSS")
                events.append({"symbol": sym, "action": "STOP_LOSS", "trade": trade_info})
                continue

            if not pos.get("tp1_hit", False):
                pt = self.risk_manager.evaluate_partial_tp1(
                    entry_price=pos["entry_price"],
                    current_stop_loss=pos["stop_loss"],
                    tp1_price=float(pos.get("tp1_price", 0.0) or 0.0),
                    tp1_hit=bool(pos.get("tp1_hit", False)),
                    qty=pos["qty"],
                    bar_high=bar_high,
                    side=pos_side,
                    bar_low=bar_low,
                    fx_rate=self._position_fx_rate(pos),
                )
                if pt.triggered:
                    pt_info = self._partial_close_tp1_sync(pos, pt)
                    events.append({"symbol": sym, "action": "PARTIAL_TP1", "trade": pt_info})
                    pos = self.db.get_position(sym)
                    if pos is None:
                        continue
                    pos_margin = float(pos.get("margin_used", 0.0) or 0.0)

            tp_hit = (bar_low <= pos["take_profit"]) if pos_side == "SHORT" else (bar_high >= pos["take_profit"])
            if tp_hit:
                trade_info = self._close_position_sync(pos, pos["take_profit"], "TAKE_PROFIT")
                events.append({"symbol": sym, "action": "TAKE_PROFIT", "trade": trade_info})
            else:
                trail_f = (
                    get_crew_sl_tp_factors(pos.get("strategy_id")).get("trailing_mult_factor", 1.0)
                    if self.config.enable_strategy_crew
                    else 1.0
                )
                new_sl, new_extreme = self.risk_manager.update_trailing_stop(
                    entry_price=pos["entry_price"],
                    current_stop_loss=pos["stop_loss"],
                    highest_price=pos["highest_price"],
                    current_high=bar_high,
                    atr=latest_atr,
                    side=pos_side,
                    current_low=bar_low,
                    trailing_mult_factor=trail_f,
                )
                sl_tightened = (new_sl < pos["stop_loss"]) if pos_side == "SHORT" else (new_sl > pos["stop_loss"])
                extreme_improved = (
                    (new_extreme < pos["highest_price"])
                    if pos_side == "SHORT"
                    else (new_extreme > pos["highest_price"])
                )
                if sl_tightened or extreme_improved:
                    new_sl_order_id = pos.get("sl_order_id", "")
                    if (
                        sl_tightened
                        and pos.get("broker_mode") == self.broker.mode
                        and self.broker.mode != "PAPER_LOCAL"
                    ):
                        new_sl_order_id = self.broker.replace_stop_loss_order(
                            symbol=sym,
                            qty=pos["qty"],
                            new_stop_loss=new_sl,
                            old_sl_order_id=new_sl_order_id,
                            pos_side=pos_side,
                        )
                    self.db.upsert_position(
                        symbol=sym,
                        qty=pos["qty"],
                        entry_price=pos["entry_price"],
                        stop_loss=new_sl,
                        take_profit=pos["take_profit"],
                        highest_price=new_extreme,
                        atr_at_entry=pos["atr_at_entry"],
                        opened_at=pos["opened_at"],
                        ai_log_id=pos.get("ai_log_id"),
                        notes=pos.get("notes", ""),
                        broker_mode=pos.get("broker_mode", self.broker.mode),
                        exchange_order_id=pos.get("exchange_order_id", ""),
                        tp1_price=float(pos.get("tp1_price", 0.0) or 0.0),
                        tp1_hit=bool(pos.get("tp1_hit", False)),
                        initial_qty=float(pos.get("initial_qty") or pos["qty"]),
                        sl_order_id=new_sl_order_id,
                        tp_order_id=pos.get("tp_order_id", ""),
                        client_order_id=pos.get("client_order_id", ""),
                        side=pos_side,
                        leverage=pos_lev,
                        margin_used=pos_margin,
                        liquidation_price=pos_liq,
                        strategy_id=str(pos.get("strategy_id") or "TREND_RIDER"),
                        **self._pos_exec_meta(pos),
                    )

        # Step 2: Drift Evaluation, Auto-Retraining, Ensemble + Bayesian Fusion, Vetting, EV/Kelly, Gemini & Execution
        all_trades_for_crew = self.db.get_trades(limit=200)
        for sym in [s.upper() for s in symbols]:
            self.funnel_tracker.record_stage("scanned")
            df = ohlcv_by_symbol.get(sym)
            if df is None or len(df) < 180:
                self.funnel_tracker.record_rejection("INSUFFICIENT_DATA")
                continue
            self.funnel_tracker.record_stage("data_fresh")

            # Evaluate historical prediction outcomes & check drift/retrain schedule
            self.drift_monitor.evaluate_pending_predictions(sym, timeframe, df)
            bundle = self.model_manager.load_bundle(sym, timeframe)
            if bundle is not None and self.config.auto_retrain_enabled:
                health = self.drift_monitor.assess_health(sym, timeframe, bundle.get("metrics"))
                if health.should_retrain and health.trigger_reason in ("DRIFT", "SCHEDULED"):
                    retrain_res = self.retrain_symbol_sync(sym, timeframe, trigger_reason=health.trigger_reason)
                    events.append(
                        {
                            "symbol": sym,
                            "action": f"AUTO_RETRAIN_{health.trigger_reason}",
                            "oos_roc_auc": retrain_res["metrics"].get("oos_roc_auc"),
                        }
                    )

            had_model_before = self.model_manager.load_bundle(sym, timeframe) is not None
            ml_snap = self.model_manager.predict_latest(sym, timeframe, df, auto_train=True)
            if not had_model_before:
                m = ml_snap.model_metrics
                self.db.insert_model_history(
                    symbol=sym,
                    timeframe=timeframe,
                    trigger_reason="INITIAL_TRAIN",
                    oos_roc_auc=m.get("oos_roc_auc", 0.5),
                    lgbm_auc=m.get("lgbm_oos_roc_auc", 0.5),
                    xgb_auc=m.get("xgb_oos_roc_auc", 0.5),
                    oos_accuracy=m.get("oos_accuracy", 0.5),
                    samples=m.get("usable_samples", 0),
                    notes=m.get("model_type", "Ensemble"),
                )

            # Track prediction for live drift scoring
            self.drift_monitor.record_prediction(
                symbol=sym,
                timeframe=timeframe,
                bar_timestamp=ml_snap.bar_timestamp,
                entry_price=ml_snap.price,
                prob_up=ml_snap.ensemble_prob,
                horizon_bars=self.config.horizon_bars,
                target_return_pct=self.config.target_return_pct,
            )

            live_price = self.last_prices.get(sym, ml_snap.price)
            deriv_snap = self.latest_derivatives.get(sym)
            ob_snap = self.latest_orderbooks.get(sym)
            bayes_res = bayesian_fuse_probability(
                prior_prob=ml_snap.prob_up,
                derivatives=deriv_snap,
                orderbook=ob_snap,
                enabled=self.config.enable_bayesian_fusion,
            )
            eff_prob_up = bayes_res.posterior_prob
            eff_buy_thr = float(getattr(ml_snap, "effective_buy_threshold", self.config.buy_prob_threshold))
            eff_sell_thr = float(getattr(ml_snap, "effective_sell_threshold", self.config.sell_prob_threshold))
            if self.config.enable_bayesian_fusion:
                eff_signal = (
                    "BUY"
                    if eff_prob_up >= eff_buy_thr
                    else ("SELL" if eff_prob_up <= eff_sell_thr else "HOLD")
                )
            else:
                eff_signal = ml_snap.signal

            macro_guard = evaluate_macro_event_guard(
                symbol=sym,
                enabled=self.config.enable_macro_calendar_guard,
                blackout_minutes=self.config.macro_blackout_minutes,
            )
            crew_sel = select_crew_strategy(
                regime=ml_snap.regime,
                signal=eff_signal,
                derivatives=deriv_snap,
                all_trades=all_trades_for_crew,
                enabled=self.config.enable_strategy_crew,
                technicals=ml_snap.technicals,
                orderbook=ob_snap,
                macro_post_event=macro_guard.post_event,
            )
            preview_side = "SHORT" if (eff_signal == "SELL" and self.config.market_type == "futures") else "LONG"
            preview_win_p = compute_side_win_prob(eff_prob_up, side=preview_side, model_metrics=ml_snap.model_metrics)
            model_quality = evaluate_model_quality(
                ml_snap.model_metrics,
                min_oos_auc=self.config.min_model_oos_auc,
                max_brier_score=self.config.max_model_brier_score,
                enabled=self.config.enable_model_quality_gate,
            )
            safe_atr = max(float(ml_snap.atr or 0.0), live_price * 0.004)
            stop_dist = max(
                safe_atr
                * self.risk_manager.params.atr_sl_mult
                * crew_sel.sl_mult_factor
                * macro_guard.sl_tighten_factor,
                live_price * 0.008,
            )
            tp_dist = max(safe_atr * self.risk_manager.params.atr_tp_mult * crew_sel.tp_mult_factor, stop_dist * 1.2)
            preview_sl = (live_price + stop_dist) if preview_side == "SHORT" else max(live_price - stop_dist, live_price * 0.5)
            preview_tp = max(live_price - tp_dist, live_price * 0.05) if preview_side == "SHORT" else (live_price + tp_dist)
            ev_preview = evaluate_ev_and_kelly(
                win_prob=preview_win_p,
                entry_price=live_price,
                stop_loss=preview_sl,
                take_profit=preview_tp,
                side=preview_side,
                fee_rate=self.risk_manager.params.fee_rate,
                slippage_rate=self.risk_manager.params.slippage_rate,
                min_ev_edge_pct=self.config.min_ev_edge_pct,
                enable_ev_gate=self.config.enable_ev_gate,
                enable_kelly_sizing=self.config.enable_kelly_sizing,
                kelly_fraction=self.config.kelly_fraction,
                base_risk_per_trade_pct=self.config.risk_per_trade_pct,
                funding_rate=float((deriv_snap or {}).get("funding_rate") or 0.0),
                horizon_bars=self.config.horizon_bars,
                is_futures=(self.config.market_type == "futures"),
            )
            vet_preview = evaluate_pre_trade_vetting(
                symbol=sym,
                side=preview_side,
                orderbook=ob_snap,
                derivatives=deriv_snap,
                recent_symbol_trades=self.db.get_trades(limit=6, symbol=sym),
                thresholds=VettingThresholds(
                    enabled=self.config.enable_microstructure_vetting,
                    max_spread_pct=self.config.max_spread_pct,
                    min_orderbook_depth_usd=self.config.vetting_min_depth_usd,
                    max_abs_funding_rate=self.config.vetting_max_abs_funding,
                    whipsaw_sl_limit=self.config.whipsaw_sl_limit,
                    whipsaw_cooldown_minutes=self.config.whipsaw_cooldown_minutes,
                ),
            )
            self.pipeline_tracker.update(
                "ML_BAYES",
                "OK",
                sym,
                f"Prior {bayes_res.prior_prob:.1%} → Post {bayes_res.posterior_prob:.1%} ({eff_signal})",
            )
            self.pipeline_tracker.update(
                "VETTING",
                "OK" if vet_preview.passed else "WARN",
                sym,
                vet_preview.summary,
            )
            self.pipeline_tracker.update(
                "EV_KELLY",
                "OK" if ev_preview.approved else "WARN",
                sym,
                f"EV {ev_preview.expected_value_pct * 100:+.2f}% · Kelly {ev_preview.kelly_size_multiplier:.2f}x",
            )

            ensemble_info = {
                "lgbm_prob": ml_snap.lgbm_prob,
                "xgb_prob": ml_snap.xgb_prob,
                "ensemble_prob": ml_snap.ensemble_prob,
                "bayesian_posterior": bayes_res.posterior_prob,
                "ev_net_pct": round(ev_preview.expected_value_pct * 100.0, 3),
                "regime": ml_snap.regime,
                "active_strategy": ml_snap.active_strategy,
                "crew_strategy": crew_sel.strategy_id,
                "regime_size_factor": ml_snap.regime_size_factor,
                "oos_roc_auc": model_quality.get("oos_roc_auc"),
                "oos_brier_score": model_quality.get("oos_brier_score"),
                "model_quality_ok": model_quality.get("passed"),
            }
            held_pos = self.db.get_position(sym)

            sym_spec = resolve_instrument(sym)
            self.latest_scans[sym] = {
                "symbol": sym,
                "asset_class": sym_spec.asset_class,
                "badge": sym_spec.badge,
                "provider": sym_spec.provider,
                "quote_currency": sym_spec.quote_currency,
                "market_open": is_market_open_utc(sym_spec),
                "timeframe": timeframe,
                "price": round(live_price, 4),
                "prob_up": round(eff_prob_up, 4),
                "prior_prob_up": ml_snap.prob_up,
                "lgbm_prob": ml_snap.lgbm_prob,
                "xgb_prob": ml_snap.xgb_prob,
                "ensemble_prob": ml_snap.ensemble_prob,
                "meta_confidence": getattr(ml_snap, "meta_confidence", 0.0),
                "calibrated": getattr(ml_snap, "calibrated", False),
                "regime": ml_snap.regime,
                "active_strategy": ml_snap.active_strategy,
                "crew_strategy": crew_sel.strategy_id,
                "crew_selection": crew_sel.to_dict(),
                "bayesian": bayes_res.to_dict(),
                "ev_evaluation": ev_preview.to_dict(),
                "vetting": vet_preview.to_dict(),
                "model_quality": model_quality,
                "regime_size_factor": ml_snap.regime_size_factor,
                "signal": eff_signal,
                "raw_ml_signal": ml_snap.signal,
                "confidence": ml_snap.confidence,
                "technicals": ml_snap.technicals,
                "derivatives": deriv_snap,
                "updated_at": utc_now_iso(),
            }

            # Case A: Open position & ML emits opposite exit signal -> close position
            held_side = str(held_pos.get("side", "LONG")).upper() if held_pos is not None else "LONG"
            should_signal_close = held_pos is not None and (
                (held_side == "LONG" and eff_signal == "SELL")
                or (held_side == "SHORT" and eff_signal == "BUY")
            )
            if held_pos is not None and should_signal_close:
                news = self.news_feed.fetch_recent_news(sym, limit=6)
                env = self.gemini_validator.validate_signal(
                    symbol=sym,
                    timeframe=timeframe,
                    ml_signal=eff_signal,
                    ml_prob_up=eff_prob_up,
                    technicals=ml_snap.technicals,
                    news_items=news,
                    force_refresh=force_ai,
                    derivatives=deriv_snap,
                    ensemble_info=ensemble_info,
                    action_context="SHORT_EXIT" if held_side == "SHORT" else "LONG_EXIT",
                    orderbook=ob_snap,
                    macro_context=macro_guard.to_dict(),
                )
                close_action = "BUY_CLOSED" if held_side == "SHORT" else "SELL_CLOSED"
                close_reason = "ML_BUY_EXIT" if held_side == "SHORT" else "ML_SELL_SIGNAL"
                ai_log_id = self.db.insert_ai_log(
                    symbol=sym,
                    timeframe=timeframe,
                    ml_prob_up=eff_prob_up,
                    ml_signal=eff_signal,
                    decision=env.result.decision,
                    sentiment_score=env.result.sentiment_score,
                    confidence=env.result.confidence,
                    size_multiplier=env.result.size_multiplier,
                    market_regime=env.result.market_regime,
                    key_catalysts=env.result.key_catalysts,
                    reasoning=env.result.reasoning,
                    model_used=env.model_used,
                    source=env.source,
                    price=live_price,
                    executed_action=close_action,
                )
                trade_info = self._close_position_sync(held_pos, live_price, close_reason, ai_log_id=ai_log_id)
                events.append({"symbol": sym, "action": close_action, "trade": trade_info})
                continue

            # Case B: Flat & ML+Bayes emits BUY (LONG) or SELL (Futures SHORT) -> deterministic guards -> LLM -> enter
            can_open_short = (
                self.config.market_type == "futures"
                and self.config.enable_short_selling
                and eff_signal == "SELL"
            )
            if held_pos is None and (eff_signal == "BUY" or can_open_short):
                self.funnel_tracker.record_stage("ml_signal")
                entry_pos_side = "SHORT" if can_open_short else "LONG"
                fresh_ok, fresh_msg = self._check_data_freshness(sym, df, timeframe)
                if not fresh_ok:
                    self.funnel_tracker.record_rejection("STALE_DATA")
                    events.append({"symbol": sym, "action": "STALE_DATA_BLOCKED", "reason": fresh_msg})
                    continue

                if not model_quality["passed"]:
                    self.funnel_tracker.record_rejection("MODEL_QUALITY_BLOCKED")
                    self.pipeline_tracker.update("ML_BAYES", "BLOCKED", sym, model_quality["reason"])
                    events.append({"symbol": sym, "action": "MODEL_QUALITY_BLOCKED", "reason": model_quality["reason"]})
                    continue

                state = self.db.get_account_state()
                cool_ok, cool_msg = self._check_loss_cooldown(state)
                if not cool_ok:
                    self.funnel_tracker.record_rejection("LOSS_COOLDOWN")
                    events.append({"symbol": sym, "action": "LOSS_COOLDOWN_BLOCKED", "reason": cool_msg})
                    continue

                current_positions = self.db.get_positions()
                equity = self._compute_equity(state["cash"], current_positions)
                breaker_ok, breaker_msg = self.risk_manager.check_circuit_breakers(
                    equity=equity,
                    peak_equity=max(state["peak_equity"], equity),
                    day_start_equity=state["day_start_equity"],
                    kill_switch=state["kill_switch"],
                )
                if not breaker_ok:
                    self.funnel_tracker.record_rejection("CIRCUIT_BREAKER")
                    self.pipeline_tracker.update("RISK_EXEC", "BLOCKED", sym, breaker_msg)
                    events.append({"symbol": sym, "action": "RISK_BLOCKED", "reason": breaker_msg})
                    continue

                if len(current_positions) >= self.risk_manager.params.max_open_positions:
                    slot_msg = f"Batas maksimum posisi terbuka ({self.risk_manager.params.max_open_positions}) sudah tercapai."
                    self.funnel_tracker.record_rejection("MAX_POSITIONS")
                    self.pipeline_tracker.update("RISK_EXEC", "BLOCKED", sym, slot_msg)
                    events.append({"symbol": sym, "action": "RISK_BLOCKED", "reason": slot_msg})
                    continue

                if not crew_sel.allowed:
                    self.funnel_tracker.record_rejection("CREW_PAUSED")
                    self.pipeline_tracker.update("RISK_EXEC", "BLOCKED", sym, f"Crew {crew_sel.strategy_id} dijeda")
                    events.append({"symbol": sym, "action": "CREW_PAUSED", "reason": crew_sel.reason})
                    continue

                if not macro_guard.allowed:
                    self.funnel_tracker.record_rejection("MACRO_EVENT_BLOCKED")
                    self.pipeline_tracker.update("RISK_EXEC", "BLOCKED", sym, macro_guard.reason)
                    events.append({"symbol": sym, "action": "MACRO_BLACKOUT", "reason": macro_guard.reason})
                    continue

                if not vet_preview.passed:
                    self.funnel_tracker.record_rejection("VETTING_BLOCKED")
                    self.pipeline_tracker.update("VETTING", "BLOCKED", sym, vet_preview.summary)
                    events.append({"symbol": sym, "action": "VETTING_BLOCKED", "reason": vet_preview.summary})
                    continue
                self.funnel_tracker.record_stage("vetting_pass")

                if not ev_preview.approved:
                    self.funnel_tracker.record_rejection("EV_GATE_BLOCKED")
                    self.pipeline_tracker.update("EV_KELLY", "BLOCKED", sym, ev_preview.reason)
                    events.append({"symbol": sym, "action": "EV_GATE_BLOCKED", "reason": ev_preview.reason})
                    continue
                self.funnel_tracker.record_stage("ev_pass")

                returns_by_symbol = {
                    s_key: np.log(s_df["close"] / s_df["close"].shift(1)).dropna()
                    for s_key, s_df in ohlcv_by_symbol.items()
                    if s_df is not None and len(s_df) >= 25
                }
                fx_rates_open = {
                    str(p.get("symbol", "")).upper(): self._position_fx_rate(p)
                    for p in current_positions
                }
                corr_guard = self.risk_manager.evaluate_correlation_and_heat(
                    candidate_symbol=sym,
                    candidate_side=entry_pos_side,
                    candidate_returns=returns_by_symbol.get(sym),
                    open_positions=current_positions,
                    returns_by_symbol=returns_by_symbol,
                    equity=equity,
                    fx_rates_by_symbol=fx_rates_open,
                )
                if not corr_guard.allowed:
                    self.funnel_tracker.record_rejection("CORRELATION_BLOCKED")
                    self.pipeline_tracker.update("RISK_EXEC", "BLOCKED", sym, corr_guard.reason)
                    events.append({"symbol": sym, "action": "CORRELATION_GUARD_BLOCKED", "reason": corr_guard.reason})
                    continue

                news = self.news_feed.fetch_recent_news(sym, limit=6)
                env = self.gemini_validator.validate_signal(
                    symbol=sym,
                    timeframe=timeframe,
                    ml_signal=eff_signal,
                    ml_prob_up=eff_prob_up,
                    technicals=ml_snap.technicals,
                    news_items=news,
                    force_refresh=force_ai,
                    derivatives=deriv_snap,
                    ensemble_info=ensemble_info,
                    action_context="SHORT_ENTRY" if entry_pos_side == "SHORT" else "LONG_ENTRY",
                    orderbook=ob_snap,
                    macro_context=macro_guard.to_dict(),
                )

                if env.result.decision == "VETO" or env.result.size_multiplier <= 0.0:
                    self.funnel_tracker.record_rejection("AI_VETOED")
                    self.pipeline_tracker.update("AI_VALIDATOR", "BLOCKED", sym, f"VETO ({env.source})")
                    self.db.insert_ai_log(
                        symbol=sym,
                        timeframe=timeframe,
                        ml_prob_up=eff_prob_up,
                        ml_signal=eff_signal,
                        decision=env.result.decision,
                        sentiment_score=env.result.sentiment_score,
                        confidence=env.result.confidence,
                        size_multiplier=env.result.size_multiplier,
                        market_regime=env.result.market_regime,
                        key_catalysts=env.result.key_catalysts,
                        reasoning=env.result.reasoning,
                        model_used=env.model_used,
                        source=env.source,
                        price=live_price,
                        executed_action="AI_VETOED",
                    )
                    self.notifier.notify_ai_veto(
                        symbol=sym,
                        ml_prob=eff_prob_up,
                        price=live_price,
                        regime=ml_snap.regime,
                        reasoning=env.result.reasoning,
                    )
                    events.append({"symbol": sym, "action": "AI_VETOED"})
                    continue

                self.funnel_tracker.record_stage("ai_approved")
                self.pipeline_tracker.update("AI_VALIDATOR", "OK", sym, f"{env.result.decision} ({env.source})")

                combined_mult = (
                    env.result.size_multiplier
                    * ml_snap.regime_size_factor
                    * crew_sel.size_multiplier
                    * corr_guard.size_multiplier
                )

                fx_rate = self._fx_rate(sym)
                side_win_prob = compute_side_win_prob(eff_prob_up, side=entry_pos_side, model_metrics=ml_snap.model_metrics)
                planner = (
                    self.risk_manager.plan_short_entry
                    if entry_pos_side == "SHORT"
                    else self.risk_manager.plan_long_entry
                )
                plan = planner(
                    symbol=sym,
                    market_price=live_price,
                    atr=ml_snap.atr,
                    cash=state["cash"],
                    equity=equity,
                    peak_equity=max(state["peak_equity"], equity),
                    day_start_equity=state["day_start_equity"],
                    open_positions_count=len(current_positions),
                    kill_switch=state["kill_switch"],
                    ai_size_multiplier=combined_mult,
                    win_prob=side_win_prob,
                    funding_rate=float((deriv_snap or {}).get("funding_rate") or 0.0),
                    sl_mult_factor=crew_sel.sl_mult_factor * macro_guard.sl_tighten_factor,
                    tp_mult_factor=crew_sel.tp_mult_factor,
                    tp1_mult_factor=crew_sel.tp1_mult_factor,
                    fx_rate=fx_rate,
                )
                if plan.approved:
                    self.funnel_tracker.record_stage("risk_pass")
                    current_exposure = sum(
                        p["qty"] * self.last_prices.get(p["symbol"], p["entry_price"]) * self._position_fx_rate(p)
                        for p in current_positions
                    )
                    sym_spec = resolve_instrument(sym)
                    try:
                        if sym_spec.provider != "ccxt":
                            # Multi-asset non-CCXT instruments always settle via safe local paper ledger
                            fill = OrderExecutionResult(
                                broker_mode="PAPER_LOCAL",
                                exchange="yahoo_paper",
                                symbol=sym,
                                side="SELL" if entry_pos_side == "SHORT" else "BUY",
                                qty=plan.qty,
                                fill_price=plan.entry_price,
                                notional=plan.qty * plan.entry_price * fx_rate,
                                fee=plan.fee,
                                slippage_cost=plan.slippage_cost,
                            )
                        else:
                            fill = self.broker.execute_entry(
                                pos_side=entry_pos_side,
                                symbol=sym,
                                qty=plan.qty,
                                market_price=live_price,
                                expected_entry=plan.entry_price,
                                expected_fee=plan.fee,
                                expected_slippage=plan.slippage_cost,
                                stop_loss=plan.stop_loss,
                                take_profit=plan.take_profit,
                                current_total_exposure_usd=current_exposure,
                            )
                    except Exception as exc:  # noqa: BLE001
                        self.funnel_tracker.record_rejection("BROKER_ERROR")
                        self.pipeline_tracker.update("RISK_EXEC", "BLOCKED", sym, f"Broker err: {exc}")
                        self.last_error = f"Broker {entry_pos_side} error ({sym}): {exc}"
                        logger.error("Broker %s execution failed for %s: %s", entry_pos_side, sym, exc)
                        events.append({"symbol": sym, "action": "BROKER_ERROR", "reason": str(exc)})
                        continue

                    self.funnel_tracker.record_stage("executed")
                    open_action = "SHORT_OPENED" if entry_pos_side == "SHORT" else "BUY_OPENED"
                    self.pipeline_tracker.update(
                        "RISK_EXEC",
                        "OK",
                        sym,
                        f"{open_action} [{crew_sel.strategy_id}] EV {plan.ev_net_pct * 100:+.2f}%",
                    )
                    ai_log_id = self.db.insert_ai_log(
                        symbol=sym,
                        timeframe=timeframe,
                        ml_prob_up=eff_prob_up,
                        ml_signal=eff_signal,
                        decision=env.result.decision,
                        sentiment_score=env.result.sentiment_score,
                        confidence=env.result.confidence,
                        size_multiplier=round(combined_mult, 2),
                        market_regime=env.result.market_regime,
                        key_catalysts=env.result.key_catalysts,
                        reasoning=env.result.reasoning,
                        model_used=env.model_used,
                        source=env.source,
                        price=fill.fill_price,
                        executed_action=f"{open_action} ({fill.broker_mode})",
                    )
                    lev = max(1, int(plan.leverage or 1))
                    actual_margin = fill.notional / lev
                    new_cash = state["cash"] - (actual_margin + fill.fee)
                    self.db.update_account_state(cash=new_cash)
                    self.db.upsert_position(
                        symbol=sym,
                        qty=fill.qty,
                        entry_price=fill.fill_price,
                        stop_loss=plan.stop_loss,
                        take_profit=plan.take_profit,
                        highest_price=fill.fill_price,
                        atr_at_entry=ml_snap.atr,
                        ai_log_id=ai_log_id,
                        notes=f"[{entry_pos_side} {lev}x · {crew_sel.strategy_id}] Bayes={eff_prob_up:.1%}, EV={plan.ev_net_pct * 100:+.2f}%, AI={env.result.decision}",
                        broker_mode=fill.broker_mode,
                        exchange_order_id=fill.exchange_order_id,
                        tp1_price=plan.tp1_price,
                        tp1_hit=False,
                        initial_qty=fill.qty,
                        sl_order_id=fill.sl_order_id,
                        tp_order_id=fill.tp_order_id,
                        client_order_id=fill.client_order_id,
                        side=entry_pos_side,
                        leverage=lev,
                        margin_used=actual_margin,
                        liquidation_price=plan.liquidation_price,
                        strategy_id=crew_sel.strategy_id,
                        order_type=fill.order_type,
                        maker_filled=fill.maker_filled,
                        expected_price=live_price,
                        spread_pct=fill.spread_pct,
                    )
                    self.notifier.notify_entry(
                        symbol=f"{sym} ({entry_pos_side} {lev}x)" if (entry_pos_side == "SHORT" or lev > 1) else sym,
                        entry_price=fill.fill_price,
                        qty=fill.qty,
                        stop_loss=plan.stop_loss,
                        take_profit=plan.take_profit,
                        ml_prob=eff_prob_up,
                        regime=f"{ml_snap.regime}/{crew_sel.strategy_id}",
                        ai_decision=env.result.decision,
                        broker_mode=fill.broker_mode,
                        reasoning=env.result.reasoning,
                    )
                    events.append(
                        {
                            "symbol": sym,
                            "action": open_action,
                            "side": entry_pos_side,
                            "strategy_id": crew_sel.strategy_id,
                            "leverage": lev,
                            "broker_mode": fill.broker_mode,
                            "exchange_order_id": fill.exchange_order_id,
                            "qty": round(fill.qty, 6),
                            "entry_price": round(fill.fill_price, 4),
                            "stop_loss": round(plan.stop_loss, 4),
                            "take_profit": round(plan.take_profit, 4),
                            "ev_net_pct": round(plan.ev_net_pct * 100.0, 3),
                        }
                    )
                else:
                    self.funnel_tracker.record_rejection("RISK_BLOCKED")
                    self.pipeline_tracker.update("RISK_EXEC", "BLOCKED", sym, plan.reason)
                    self.db.insert_ai_log(
                        symbol=sym,
                        timeframe=timeframe,
                        ml_prob_up=eff_prob_up,
                        ml_signal=eff_signal,
                        decision=env.result.decision,
                        sentiment_score=env.result.sentiment_score,
                        confidence=env.result.confidence,
                        size_multiplier=round(combined_mult, 2),
                        market_regime=env.result.market_regime,
                        key_catalysts=env.result.key_catalysts,
                        reasoning=f"{env.result.reasoning} [Risk Guardrail: {plan.reason}]",
                        model_used=env.model_used,
                        source=env.source,
                        price=live_price,
                        executed_action="RISK_BLOCKED",
                    )
                    events.append({"symbol": sym, "action": "RISK_BLOCKED", "reason": plan.reason})
                continue

            # Case C: HOLD or already holding without exit trigger
            if log_neutral or force_ai:
                news = self.news_feed.fetch_recent_news(sym, limit=5)
                env = self.gemini_validator.validate_signal(
                    symbol=sym,
                    timeframe=timeframe,
                    ml_signal=ml_snap.signal,
                    ml_prob_up=ml_snap.prob_up,
                    technicals=ml_snap.technicals,
                    news_items=news,
                    force_refresh=force_ai,
                    derivatives=deriv_snap,
                    ensemble_info=ensemble_info,
                )
                self.db.insert_ai_log(
                    symbol=sym,
                    timeframe=timeframe,
                    ml_prob_up=ml_snap.prob_up,
                    ml_signal=ml_snap.signal,
                    decision=env.result.decision,
                    sentiment_score=env.result.sentiment_score,
                    confidence=env.result.confidence,
                    size_multiplier=env.result.size_multiplier,
                    market_regime=env.result.market_regime,
                    key_catalysts=env.result.key_catalysts,
                    reasoning=env.result.reasoning,
                    model_used=env.model_used,
                    source=env.source,
                    price=live_price,
                    executed_action="HOLD_MONITORING" if held_pos else "SCAN_HOLD",
                )
                events.append({"symbol": sym, "action": "SCAN_HOLD", "prob_up": ml_snap.prob_up, "regime": ml_snap.regime})

        # Step 3: Record equity snapshot & update peak equity
        state = self.db.get_account_state()
        positions_after = self.db.get_positions()
        positions_value = sum(
            sum(
                self._position_margin_and_upnl(
                    p,
                    self.last_prices.get(p["symbol"], p["entry_price"]),
                    fx_rate=self._position_fx_rate(p),
                )
            )
            for p in positions_after
        )
        open_orders = self.db.get_open_orders(status="OPEN")
        price_alerts = self.db.get_price_alerts(active_only=False, limit=60)
        reserved_open = sum(float(o.get("margin_reserved") or 0.0) for o in open_orders)
        equity = state["cash"] + reserved_open + positions_value
        peak_equity = max(state["peak_equity"], equity)
        dd_pct = ((peak_equity - equity) / peak_equity * 100.0) if peak_equity > 0 else 0.0
        self.db.update_account_state(peak_equity=peak_equity)
        self.db.insert_equity_snapshot(
            equity=equity,
            cash=state["cash"],
            positions_value=positions_value,
            drawdown_pct=dd_pct,
        )
        self._persist_quant_telemetry()
        self.last_cycle_at = utc_now_iso()

        return {
            "cycle_at": self.last_cycle_at,
            "symbols_scanned": [s.upper() for s in symbols],
            "events": events,
            "summary": self.get_portfolio_summary(refresh_prices=False),
        }

    def analyze_symbol_sync(self, symbol: str) -> dict[str, Any]:
        """Force fresh Ensemble + Bayesian Fusion + Vetting + EV/Kelly + Gemini analysis for a single symbol."""
        sym = normalize_instrument_symbol(symbol)
        tf = self.config.timeframe
        df = self._fetch_enriched_ohlcv(sym, tf, self.config.history_bars)
        self._last_ohlcv_cache[sym] = df
        price = self.market_data.fetch_ticker_price(sym)
        self.last_prices[sym] = price
        deriv_snap = self.derivatives_service.fetch_live_snapshot(sym, tf)
        self.latest_derivatives[sym] = deriv_snap
        ob_snap = self.get_orderbook_snapshot(sym, depth=10)

        ml_snap = self.model_manager.predict_latest(sym, tf, df, auto_train=True)
        bayes_res = bayesian_fuse_probability(
            prior_prob=ml_snap.prob_up,
            derivatives=deriv_snap,
            orderbook=ob_snap,
            enabled=self.config.enable_bayesian_fusion,
        )
        eff_prob_up = bayes_res.posterior_prob
        eff_buy_thr = float(getattr(ml_snap, "effective_buy_threshold", self.config.buy_prob_threshold))
        eff_sell_thr = float(getattr(ml_snap, "effective_sell_threshold", self.config.sell_prob_threshold))
        eff_signal = (
            ("BUY" if eff_prob_up >= eff_buy_thr else ("SELL" if eff_prob_up <= eff_sell_thr else "HOLD"))
            if self.config.enable_bayesian_fusion
            else ml_snap.signal
        )
        macro_guard = evaluate_macro_event_guard(
            symbol=sym,
            enabled=self.config.enable_macro_calendar_guard,
            blackout_minutes=self.config.macro_blackout_minutes,
        )
        crew_sel = select_crew_strategy(
            regime=ml_snap.regime,
            signal=eff_signal,
            derivatives=deriv_snap,
            all_trades=self.db.get_trades(limit=200),
            enabled=self.config.enable_strategy_crew,
            technicals=ml_snap.technicals,
            orderbook=ob_snap,
            macro_post_event=macro_guard.post_event,
        )
        preview_side = "SHORT" if (eff_signal == "SELL" and self.config.market_type == "futures") else "LONG"
        safe_atr = max(float(ml_snap.atr or 0.0), price * 0.004)
        stop_dist = max(safe_atr * self.risk_manager.params.atr_sl_mult, price * 0.008)
        tp_dist = max(safe_atr * self.risk_manager.params.atr_tp_mult, stop_dist * 1.4)
        preview_sl = (price + stop_dist) if preview_side == "SHORT" else max(price - stop_dist, price * 0.5)
        preview_tp = max(price - tp_dist, price * 0.05) if preview_side == "SHORT" else (price + tp_dist)
        model_quality = evaluate_model_quality(
            ml_snap.model_metrics,
            min_oos_auc=self.config.min_model_oos_auc,
            max_brier_score=self.config.max_model_brier_score,
            enabled=self.config.enable_model_quality_gate,
        )
        ev_preview = evaluate_ev_and_kelly(
            win_prob=compute_side_win_prob(eff_prob_up, side=preview_side, model_metrics=ml_snap.model_metrics),
            entry_price=price,
            stop_loss=preview_sl,
            take_profit=preview_tp,
            side=preview_side,
            fee_rate=self.risk_manager.params.fee_rate,
            slippage_rate=self.risk_manager.params.slippage_rate,
            min_ev_edge_pct=self.config.min_ev_edge_pct,
            enable_ev_gate=self.config.enable_ev_gate,
            enable_kelly_sizing=self.config.enable_kelly_sizing,
            kelly_fraction=self.config.kelly_fraction,
            base_risk_per_trade_pct=self.config.risk_per_trade_pct,
            funding_rate=float((deriv_snap or {}).get("funding_rate") or 0.0),
            horizon_bars=self.config.horizon_bars,
            is_futures=(self.config.market_type == "futures"),
        )
        vet_preview = evaluate_pre_trade_vetting(
            symbol=sym,
            side=preview_side,
            orderbook=ob_snap,
            derivatives=deriv_snap,
            recent_symbol_trades=self.db.get_trades(limit=6, symbol=sym),
            thresholds=VettingThresholds(
                enabled=self.config.enable_microstructure_vetting,
                max_spread_pct=self.config.max_spread_pct,
                min_orderbook_depth_usd=self.config.vetting_min_depth_usd,
                max_abs_funding_rate=self.config.vetting_max_abs_funding,
                whipsaw_sl_limit=self.config.whipsaw_sl_limit,
                whipsaw_cooldown_minutes=self.config.whipsaw_cooldown_minutes,
            ),
        )
        ensemble_info = {
            "lgbm_prob": ml_snap.lgbm_prob,
            "xgb_prob": ml_snap.xgb_prob,
            "ensemble_prob": ml_snap.ensemble_prob,
            "bayesian_posterior": bayes_res.posterior_prob,
            "ev_net_pct": round(ev_preview.expected_value_pct * 100.0, 3),
            "regime": ml_snap.regime,
            "active_strategy": ml_snap.active_strategy,
            "crew_strategy": crew_sel.strategy_id,
            "regime_size_factor": ml_snap.regime_size_factor,
            "oos_roc_auc": model_quality.get("oos_roc_auc"),
            "oos_brier_score": model_quality.get("oos_brier_score"),
            "model_quality_ok": model_quality.get("passed"),
        }
        news = self.news_feed.fetch_recent_news(sym, limit=6)
        env = self.gemini_validator.validate_signal(
            symbol=sym,
            timeframe=tf,
            ml_signal=eff_signal,
            ml_prob_up=eff_prob_up,
            technicals=ml_snap.technicals,
            news_items=news,
            force_refresh=True,
            derivatives=deriv_snap,
            ensemble_info=ensemble_info,
            action_context="DEEP_ANALYSIS" if eff_signal == "HOLD" else ("SHORT_ENTRY" if eff_signal == "SELL" and self.config.market_type == "futures" else "LONG_ENTRY"),
            orderbook=ob_snap,
            macro_context=macro_guard.to_dict(),
        )
        log_id = self.db.insert_ai_log(
            symbol=sym,
            timeframe=tf,
            ml_prob_up=eff_prob_up,
            ml_signal=eff_signal,
            decision=env.result.decision,
            sentiment_score=env.result.sentiment_score,
            confidence=env.result.confidence,
            size_multiplier=env.result.size_multiplier,
            market_regime=env.result.market_regime,
            key_catalysts=env.result.key_catalysts,
            reasoning=env.result.reasoning,
            model_used=env.model_used,
            source=env.source,
            price=price,
            executed_action="ON_DEMAND_ANALYSIS",
        )
        self.pipeline_tracker.update("ML_BAYES", "OK", sym, f"Prior {bayes_res.prior_prob:.1%} → Post {bayes_res.posterior_prob:.1%}")
        self.pipeline_tracker.update("VETTING", "OK" if vet_preview.passed else "WARN", sym, vet_preview.summary)
        self.pipeline_tracker.update("EV_KELLY", "OK" if ev_preview.approved else "WARN", sym, f"EV {ev_preview.expected_value_pct * 100:+.2f}%")
        self.pipeline_tracker.update("AI_VALIDATOR", "OK" if env.result.decision != "VETO" else "BLOCKED", sym, f"{env.result.decision} ({env.source})")
        self._persist_quant_telemetry()
        deep_analysis = self._build_deep_analysis_brief(
            symbol=sym,
            timeframe=tf,
            price=price,
            eff_signal=eff_signal,
            eff_prob_up=eff_prob_up,
            ml_snap=ml_snap,
            bayes_res=bayes_res.to_dict(),
            ev_eval=ev_preview.to_dict(),
            vet=vet_preview.to_dict(),
            model_quality=model_quality,
            macro_guard=macro_guard.to_dict(),
            orderbook=ob_snap,
            derivatives=deriv_snap,
            stop_loss=preview_sl,
            take_profit=preview_tp,
            ai_reasoning=env.result.reasoning,
            ai_decision=env.result.decision,
        )
        self.latest_scans[sym] = {
            "symbol": sym,
            "timeframe": tf,
            "price": round(price, 4),
            "prob_up": round(eff_prob_up, 4),
            "prior_prob_up": ml_snap.prob_up,
            "lgbm_prob": ml_snap.lgbm_prob,
            "xgb_prob": ml_snap.xgb_prob,
            "ensemble_prob": ml_snap.ensemble_prob,
            "regime": ml_snap.regime,
            "active_strategy": ml_snap.active_strategy,
            "crew_strategy": crew_sel.strategy_id,
            "crew_selection": crew_sel.to_dict(),
            "bayesian": bayes_res.to_dict(),
            "ev_evaluation": ev_preview.to_dict(),
            "vetting": vet_preview.to_dict(),
            "model_quality": model_quality,
            "deep_analysis": deep_analysis,
            "regime_size_factor": ml_snap.regime_size_factor,
            "signal": eff_signal,
            "raw_ml_signal": ml_snap.signal,
            "confidence": ml_snap.confidence,
            "technicals": ml_snap.technicals,
            "derivatives": deriv_snap,
            "updated_at": utc_now_iso(),
        }
        return {
            "log_id": log_id,
            "symbol": sym,
            "timeframe": tf,
            "price": round(price, 4),
            "ml_prob_up": round(eff_prob_up, 4),
            "ml_signal": eff_signal,
            "ensemble": ensemble_info,
            "bayesian": bayes_res.to_dict(),
            "ev_evaluation": ev_preview.to_dict(),
            "vetting": vet_preview.to_dict(),
            "model_quality": model_quality,
            "deep_analysis": deep_analysis,
            "crew_selection": crew_sel.to_dict(),
            "orderbook": ob_snap,
            "derivatives": deriv_snap,
            "technicals": ml_snap.technicals,
            "validation": env.result.model_dump(),
            "model_used": env.model_used,
            "source": env.source,
        }

    @staticmethod
    def _build_deep_analysis_brief(
        *,
        symbol: str,
        timeframe: str,
        price: float,
        eff_signal: str,
        eff_prob_up: float,
        ml_snap: Any,
        bayes_res: dict[str, Any],
        ev_eval: dict[str, Any],
        vet: dict[str, Any],
        model_quality: dict[str, Any],
        macro_guard: dict[str, Any],
        orderbook: dict[str, Any] | None,
        derivatives: dict[str, Any] | None,
        stop_loss: float,
        take_profit: float,
        ai_reasoning: str,
        ai_decision: str,
    ) -> dict[str, Any]:
        """Synthesize multi-angle structured analyst brief grounded strictly in live metrics."""
        tech = ml_snap.technicals or {}
        mtf4 = float(tech.get("mtf_4x_ema_trend", 0.0) or 0.0)
        mtf16 = float(tech.get("mtf_16x_ema_trend", 0.0) or 0.0)
        eff_ratio = float(tech.get("efficiency_ratio_14", 0.5) or 0.5)
        rsi = float(tech.get("rsi_14", 50.0) or 50.0)
        adx = float(tech.get("adx_14", 20.0) or 20.0)
        btc_rs = float(tech.get("btc_rel_strength_12", 0.0) or 0.0)

        mtf_bias = (
            "BULLISH_ALIGNED"
            if mtf4 > 0 and mtf16 > 0
            else ("BEARISH_ALIGNED" if mtf4 < 0 and mtf16 < 0 else "MIXED_TRANSITION")
        )
        auc = model_quality.get("oos_roc_auc")
        edge_grade = (
            "HIGH_CONVICTION"
            if (model_quality.get("passed") and auc is not None and float(auc) >= 0.55 and ev_eval.get("approved"))
            else ("MODERATE" if (model_quality.get("passed") and ev_eval.get("approved")) else "DEFENSIVE_NO_EDGE")
        )
        risks: list[str] = []
        if not model_quality.get("passed", True):
            risks.append(str(model_quality.get("reason") or "Model Quality Gate tidak lolos"))
        if not vet.get("passed", True):
            risks.append(str(vet.get("summary") or "Vetting mikrostruktur gagal"))
        if not ev_eval.get("approved", True):
            risks.append(str(ev_eval.get("reason") or "EV_net negatif / di bawah ambang"))
        if not macro_guard.get("allowed", True):
            risks.append(str(macro_guard.get("reason") or "Macro blackout aktif"))
        if orderbook and orderbook.get("is_synthetic"):
            risks.append(f"Orderbook bukan L2 bursa langsung ({orderbook.get('source')})")
        if rsi >= 70:
            risks.append(f"RSI overbought ({rsi:.1f})")
        elif rsi <= 30:
            risks.append(f"RSI oversold ({rsi:.1f})")

        return {
            "symbol": symbol,
            "timeframe": timeframe,
            "stance": f"{eff_signal} ({edge_grade})",
            "ai_verdict": ai_decision,
            "mtf_structure": {
                "bias": mtf_bias,
                "regime": ml_snap.regime,
                "mtf_4x_ema_trend": round(mtf4, 5),
                "mtf_16x_ema_trend": round(mtf16, 5),
                "efficiency_ratio": round(eff_ratio, 3),
                "adx_14": round(adx, 2),
                "rsi_14": round(rsi, 2),
                "btc_rel_strength_12": round(btc_rs, 5),
            },
            "statistical_edge": {
                "prior_prob": round(float(bayes_res.get("prior_prob", ml_snap.prob_up)), 4),
                "posterior_prob": round(float(eff_prob_up), 4),
                "oos_roc_auc": auc,
                "oos_brier_score": model_quality.get("oos_brier_score"),
                "quality_passed": bool(model_quality.get("passed", True)),
                "ev_net_pct": ev_eval.get("expected_value_pct"),
                "rr_ratio": ev_eval.get("rr_ratio"),
            },
            "microstructure_and_macro": {
                "orderbook_source": (orderbook or {}).get("source", "NONE"),
                "spread_pct": round(float((orderbook or {}).get("spread_pct", 0.0)) * 100.0, 4),
                "obi": round(float((orderbook or {}).get("obi", 0.0)), 3),
                "funding_rate_bps": (derivatives or {}).get("funding_rate_bps", 0.0),
                "fear_greed": (derivatives or {}).get("fear_greed_value", 50),
                "macro_status": macro_guard.get("reason", "Normal"),
            },
            "levels": {
                "spot_price": round(price, 6),
                "invalidation_sl": round(stop_loss, 6),
                "target_tp": round(take_profit, 6),
            },
            "key_risks": risks or ["Tidak ada pelanggaran guardrail saat ini."],
            "analyst_summary": ai_reasoning,
        }

    def manual_open_position_sync(
        self,
        symbol: str,
        side: str = "LONG",
        size_multiplier: float = 1.0,
        dry_run: bool = False,
        note: str = "",
        order_mode: str = "AUTO",
        limit_price: float | None = None,
    ) -> dict[str, Any]:
        """Preview or execute a manual LONG/SHORT entry guarded strictly by RiskManager."""
        sym_spec = resolve_instrument(symbol)
        sym = sym_spec.symbol
        req_side = "SHORT" if str(side).upper() == "SHORT" else "LONG"
        clean_omode = str(order_mode or "AUTO").upper()
        if clean_omode not in ("AUTO", "MARKET", "LIMIT", "LIMIT_GTC"):
            clean_omode = "AUTO"
        eff_limit: float | None = None
        if clean_omode in ("LIMIT", "LIMIT_GTC"):
            if limit_price is None or float(limit_price) <= 0:
                raise ValueError(f"Harga Limit wajib diisi > 0 untuk mode {clean_omode}.")
            eff_limit = float(limit_price)

        if req_side == "SHORT" and not (self.config.market_type == "futures" and self.config.enable_short_selling):
            raise ValueError("Entry SHORT hanya tersedia saat Market Type = Futures dan Short Selling aktif.")

        if self.db.get_position(sym) is not None and not dry_run:
            raise ValueError(f"Sudah ada posisi aktif pada {sym}. Tutup dulu sebelum membuka posisi baru.")
        if clean_omode == "LIMIT_GTC" and not dry_run:
            existing_open = self.db.get_open_orders(status="OPEN", symbol=sym)
            if existing_open:
                raise ValueError(f"Sudah ada Limit GTC order aktif pada {sym}. Batalkan dulu jika ingin ganti harga.")

        tf = self.config.timeframe
        df = self._last_ohlcv_cache.get(sym)
        if df is None or len(df) < 30:
            df = self.market_data.fetch_ohlcv(sym, timeframe=tf, limit=240, use_cache=True)
            self._last_ohlcv_cache[sym] = df

        live_price = self.market_data.fetch_ticker_price(sym)
        self.last_prices[sym] = live_price
        self.last_price_timestamps[sym] = time.time()
        ref_px = eff_limit if eff_limit else live_price

        # Estimate ATR(14) from OHLCV safely
        high = df["high"].astype(float)
        low = df["low"].astype(float)
        close = df["close"].astype(float)
        tr = pd.concat(
            [(high - low), (high - close.shift(1)).abs(), (low - close.shift(1)).abs()],
            axis=1,
        ).max(axis=1)
        atr_val = float(tr.rolling(14, min_periods=5).mean().iloc[-1])
        if not np.isfinite(atr_val) or atr_val <= 0:
            atr_val = ref_px * 0.015

        state = self.db.get_account_state()
        current_positions = self.db.get_positions()
        equity = self._compute_equity(state["cash"], current_positions)
        fx_rate = self._fx_rate(sym)
        mult = max(0.05, min(1.0, float(size_multiplier or 1.0)))

        planner = self.risk_manager.plan_short_entry if req_side == "SHORT" else self.risk_manager.plan_long_entry
        plan = planner(
            symbol=sym,
            market_price=ref_px,
            atr=atr_val,
            cash=state["cash"],
            equity=equity,
            peak_equity=max(state["peak_equity"], equity),
            day_start_equity=state["day_start_equity"],
            open_positions_count=len(current_positions),
            kill_switch=state["kill_switch"],
            ai_size_multiplier=mult,
            win_prob=None,  # Manual override skips ML EV gate while keeping hard risk limits
            fx_rate=fx_rate,
        )
        if not plan.approved:
            raise ValueError(plan.reason)

        effective_broker_mode = "PAPER_LOCAL" if sym_spec.provider != "ccxt" else self.broker.mode
        preview = {
            "dry_run": bool(dry_run),
            "resting": clean_omode == "LIMIT_GTC",
            "symbol": sym,
            "asset_class": sym_spec.asset_class,
            "badge": sym_spec.badge,
            "quote_currency": sym_spec.quote_currency,
            "fx_rate": fx_rate,
            "side": req_side,
            "order_mode": clean_omode,
            "limit_price": round(eff_limit, 6) if eff_limit else None,
            "leverage": plan.leverage,
            "qty": round(plan.qty, 6),
            "entry_price": round(eff_limit or plan.entry_price, 6),
            "stop_loss": round(plan.stop_loss, 6),
            "tp1_price": round(plan.tp1_price, 6),
            "take_profit": round(plan.take_profit, 6),
            "liquidation_price": round(plan.liquidation_price, 6),
            "notional_usd": round(plan.notional, 2),
            "margin_required_usd": round(plan.margin_required, 2),
            "fee_usd": round(plan.fee, 4),
            "risk_amount_usd": round(plan.risk_amount, 2),
            "broker_mode": effective_broker_mode,
        }
        if dry_run:
            return preview

        note_clean = note.strip() or f"Manual {req_side} Ticket"
        if clean_omode == "LIMIT_GTC" and eff_limit is not None:
            lev = max(1, int(plan.leverage or 1))
            if sym_spec.provider != "ccxt":
                ord_res = {
                    "broker_mode": "PAPER_LOCAL",
                    "symbol": sym,
                    "qty": plan.qty,
                    "limit_price": eff_limit,
                    "client_order_id": f"PAPER_{int(time.time() * 1000)}_{sym.replace('/', '')[:6]}",
                    "exchange_order_id": "",
                    "status": "OPEN",
                    "filled_qty": 0.0,
                    "fill_price": eff_limit,
                    "fee": 0.0,
                }
            else:
                ord_res = self.broker.place_limit_gtc_order(
                    pos_side=req_side,
                    symbol=sym,
                    qty=plan.qty,
                    limit_price=eff_limit,
                    current_total_exposure_usd=sum(
                        p["qty"] * self.last_prices.get(p["symbol"], p["entry_price"]) * self._position_fx_rate(p)
                        for p in current_positions
                    ),
                )
            ord_qty = float(ord_res.get("qty") or plan.qty)
            ord_px = float(ord_res.get("limit_price") or eff_limit)
            margin_reserved = (ord_qty * ord_px * fx_rate) / lev
            if state["cash"] < margin_reserved:
                raise ValueError(
                    f"Saldo free tidak cukup untuk menahan margin GTC (${margin_reserved:.2f} > ${state['cash']:.2f})."
                )
            self.db.update_account_state(cash=state["cash"] - margin_reserved)
            open_row = self.db.upsert_open_order(
                client_order_id=str(ord_res["client_order_id"]),
                symbol=sym,
                side=req_side,
                qty=ord_qty,
                limit_price=ord_px,
                stop_loss=plan.stop_loss,
                take_profit=plan.take_profit,
                tp1_price=plan.tp1_price,
                atr_at_entry=atr_val,
                leverage=lev,
                margin_reserved=margin_reserved,
                strategy_id="MANUAL_GTC",
                notes=f"[GTC {req_side} {lev}x] {note_clean}",
                status="OPEN",
                broker_mode=str(ord_res.get("broker_mode") or effective_broker_mode),
                exchange_order_id=str(ord_res.get("exchange_order_id") or ""),
                expected_price=live_price,
            )
            self._exchange_balance_cache = None
            immediate_fill = str(ord_res.get("status") or "").upper() == "FILLED"
            if not immediate_fill and str(open_row["broker_mode"]) == "PAPER_LOCAL":
                immediate_fill = (live_price <= ord_px) if req_side == "LONG" else (live_price >= ord_px)
            if immediate_fill:
                promoted = self.promote_filled_open_order_sync(
                    open_row,
                    fill_price=float(ord_res.get("fill_price") or ord_px),
                    filled_qty=float(ord_res.get("filled_qty") or ord_qty),
                    fill_fee=float(ord_res["fee"]) if float(ord_res.get("fee") or 0.0) > 0 else None,
                    exchange_order_id=str(ord_res.get("exchange_order_id") or ""),
                )
                return {
                    **preview,
                    "dry_run": False,
                    "resting": False,
                    "order_status": "FILLED",
                    "client_order_id": open_row["client_order_id"],
                    "exchange_order_id": open_row["exchange_order_id"],
                    "promoted": promoted,
                    "summary": self.get_portfolio_summary(refresh_prices=False),
                }
            return {
                **preview,
                "dry_run": False,
                "resting": True,
                "order_status": "OPEN",
                "order": open_row,
                "client_order_id": open_row["client_order_id"],
                "exchange_order_id": open_row["exchange_order_id"],
                "summary": self.get_portfolio_summary(refresh_prices=False),
            }

        current_exposure = sum(
            p["qty"] * self.last_prices.get(p["symbol"], p["entry_price"]) * self._position_fx_rate(p)
            for p in current_positions
        )
        if sym_spec.provider != "ccxt":
            sim_fill_px = eff_limit or plan.entry_price
            fill = OrderExecutionResult(
                broker_mode="PAPER_LOCAL",
                exchange="yahoo_paper",
                symbol=sym,
                side="SELL" if req_side == "SHORT" else "BUY",
                qty=plan.qty,
                fill_price=sim_fill_px,
                notional=plan.qty * sim_fill_px * fx_rate,
                fee=plan.fee,
                slippage_cost=0.0 if eff_limit else plan.slippage_cost,
            )
        else:
            fill = self.broker.execute_entry(
                pos_side=req_side,
                symbol=sym,
                qty=plan.qty,
                market_price=live_price,
                expected_entry=plan.entry_price,
                expected_fee=plan.fee,
                expected_slippage=plan.slippage_cost,
                stop_loss=plan.stop_loss,
                take_profit=plan.take_profit,
                current_total_exposure_usd=current_exposure,
                limit_price=eff_limit,
                force_order_type=None if clean_omode == "AUTO" else clean_omode,
            )

        lev = max(1, int(plan.leverage or 1))
        actual_margin = fill.notional / lev
        new_cash = state["cash"] - (actual_margin + fill.fee)
        self.db.update_account_state(cash=new_cash)
        self.db.upsert_position(
            symbol=sym,
            qty=fill.qty,
            entry_price=fill.fill_price,
            stop_loss=plan.stop_loss,
            take_profit=plan.take_profit,
            highest_price=fill.fill_price,
            atr_at_entry=atr_val,
            notes=f"[MANUAL {req_side} {lev}x] {note_clean}",
            broker_mode=fill.broker_mode,
            exchange_order_id=fill.exchange_order_id,
            tp1_price=plan.tp1_price,
            tp1_hit=False,
            initial_qty=fill.qty,
            sl_order_id=fill.sl_order_id,
            tp_order_id=fill.tp_order_id,
            client_order_id=fill.client_order_id,
            side=req_side,
            leverage=lev,
            margin_used=actual_margin,
            liquidation_price=plan.liquidation_price,
            strategy_id="MANUAL_TICKET",
            order_type=fill.order_type,
            maker_filled=fill.maker_filled,
            expected_price=live_price,
            spread_pct=fill.spread_pct,
        )
        self.notifier.notify_entry(
            symbol=f"{sym} (MANUAL {req_side} {lev}x)",
            entry_price=fill.fill_price,
            qty=fill.qty,
            stop_loss=plan.stop_loss,
            take_profit=plan.take_profit,
            ml_prob=0.5,
            regime="MANUAL",
            ai_decision="MANUAL_OVERRIDE",
            broker_mode=fill.broker_mode,
            reasoning=note_clean,
        )
        self._exchange_balance_cache = None
        return {
            **preview,
            "dry_run": False,
            "entry_price": round(fill.fill_price, 6),
            "qty": round(fill.qty, 6),
            "notional_usd": round(fill.notional, 2),
            "margin_required_usd": round(actual_margin, 2),
            "fee_usd": round(fill.fee, 4),
            "broker_mode": fill.broker_mode,
            "exchange_order_id": fill.exchange_order_id,
            "summary": self.get_portfolio_summary(refresh_prices=False),
        }

    async def manual_open_position(
        self,
        symbol: str,
        side: str = "LONG",
        size_multiplier: float = 1.0,
        dry_run: bool = False,
        note: str = "",
        order_mode: str = "AUTO",
        limit_price: float | None = None,
    ) -> dict[str, Any]:
        """Thread/async-safe manual position open/preview serialized against trading cycles."""
        async with self._cycle_lock:
            res = await asyncio.to_thread(
                self.manual_open_position_sync,
                symbol,
                side,
                size_multiplier,
                dry_run,
                note,
                order_mode,
                limit_price,
            )
            if not dry_run:
                if res.get("resting") and res.get("order_status") == "OPEN":
                    await self._broadcast("open_order_placed", res)
                else:
                    await self._broadcast("position_opened", res)
            return res

    def _finalize_canceled_open_order_sync(
        self, open_ord: dict[str, Any], status: str = "CANCELED"
    ) -> dict[str, Any] | None:
        cid = str(open_ord.get("client_order_id") or "")
        if not cid:
            return None
        fresh = self.db.get_open_order_by_client_id(cid)
        if fresh is None or str(fresh.get("status", "")).upper() != "OPEN":
            return None
        reserved = float(fresh.get("margin_reserved") or 0.0)
        if reserved > 0:
            state = self.db.get_account_state()
            self.db.update_account_state(cash=float(state["cash"]) + reserved)
        updated = self.db.update_open_order_status(cid, status)
        return {
            "order": updated,
            "refunded_margin": round(reserved, 4),
            "summary": self.get_portfolio_summary(refresh_prices=False),
        }

    def promote_filled_open_order_sync(
        self,
        open_ord: dict[str, Any],
        fill_price: float,
        filled_qty: float | None = None,
        fill_fee: float | None = None,
        exchange_order_id: str = "",
    ) -> dict[str, Any] | None:
        cid = str(open_ord.get("client_order_id") or "")
        fresh = self.db.get_open_order_by_client_id(cid) if cid else open_ord
        if fresh is None or str(fresh.get("status", "")).upper() != "OPEN":
            return None

        sym = str(fresh["symbol"])
        if self.db.get_position(sym) is not None:
            self._finalize_canceled_open_order_sync(fresh, "CANCELED")
            return None

        pos_side = "SHORT" if str(fresh.get("side", "LONG")).upper() == "SHORT" else "LONG"
        lev = max(1, int(fresh.get("leverage", 1) or 1))
        qty = float(filled_qty if (filled_qty and filled_qty > 0) else fresh["qty"])
        px = float(fill_price if fill_price > 0 else fresh["limit_price"])
        fx_rate = self._fx_rate(sym)
        notional = qty * px * fx_rate
        actual_margin = notional / lev
        reserved = float(fresh.get("margin_reserved") or 0.0)
        fee = (
            float(fill_fee)
            if (fill_fee is not None and fill_fee >= 0)
            else (notional * self.risk_manager.params.fee_rate * 0.4)
        )

        # Rebalance cash: return reserved margin and deduct actual fill margin + maker fee
        state = self.db.get_account_state()
        new_cash = max(0.0, float(state["cash"]) + reserved - (actual_margin + fee))
        self.db.update_account_state(cash=new_cash)

        sl = float(fresh.get("stop_loss") or 0.0)
        tp = float(fresh.get("take_profit") or 0.0)
        if sl <= 0:
            sl = px * (1.03 if pos_side == "SHORT" else 0.97)
        if tp <= 0:
            tp = px * (0.94 if pos_side == "SHORT" else 1.06)
        tp1 = float(fresh.get("tp1_price") or (px + (tp - px) * 0.5))

        broker_mode = str(fresh.get("broker_mode") or self.broker.mode)
        ex_oid = exchange_order_id or str(fresh.get("exchange_order_id") or "")
        sl_order_id = ""
        tp_order_id = ""
        if broker_mode != "PAPER_LOCAL" and self.broker.mode == broker_mode and self.broker.enable_exchange_native_sl_tp:
            prot = self.broker.place_protective_orders(
                symbol=sym, qty=qty, stop_loss=sl, take_profit=tp, pos_side=pos_side
            )
            sl_order_id = prot.get("sl_order_id", "")
            tp_order_id = prot.get("tp_order_id", "")

        liq_px = (
            px * (1.0 + max(0.05, (1.0 / lev) * 0.92))
            if pos_side == "SHORT"
            else px * max(0.05, 1.0 - (1.0 / lev) * 0.92)
        )
        self.db.update_open_order_status(cid, "FILLED", exchange_order_id=ex_oid or None)
        self.db.upsert_position(
            symbol=sym,
            qty=qty,
            entry_price=px,
            stop_loss=sl,
            take_profit=tp,
            highest_price=px,
            atr_at_entry=float(fresh.get("atr_at_entry") or (px * 0.015)),
            ai_log_id=fresh.get("ai_log_id"),
            notes=str(fresh.get("notes") or f"[GTC FILLED {pos_side}]"),
            broker_mode=broker_mode,
            exchange_order_id=ex_oid,
            tp1_price=tp1,
            tp1_hit=False,
            initial_qty=qty,
            sl_order_id=sl_order_id,
            tp_order_id=tp_order_id,
            client_order_id=cid,
            side=pos_side,
            leverage=lev,
            margin_used=actual_margin,
            liquidation_price=liq_px,
            strategy_id=str(fresh.get("strategy_id") or "MANUAL_GTC"),
            order_type="LIMIT_GTC",
            maker_filled=True,
            expected_price=float(fresh.get("expected_price") or px),
            spread_pct=0.0,
        )
        self.notifier.notify_entry(
            symbol=f"{sym} (GTC FILLED {pos_side} {lev}x)",
            entry_price=px,
            qty=qty,
            stop_loss=sl,
            take_profit=tp,
            ml_prob=0.5,
            regime="LIMIT_GTC",
            ai_decision="FILLED",
            broker_mode=broker_mode,
            reasoning=f"Limit GTC @ ${px:.4f} terisi penuh.",
        )
        self._exchange_balance_cache = None
        return {
            "symbol": sym,
            "side": pos_side,
            "client_order_id": cid,
            "exchange_order_id": ex_oid,
            "entry_price": round(px, 6),
            "qty": round(qty, 6),
            "summary": self.get_portfolio_summary(refresh_prices=False),
        }

    def cancel_open_order_sync(self, client_order_id: str) -> dict[str, Any]:
        ord_row = self.db.get_open_order_by_client_id(client_order_id)
        if ord_row is None or str(ord_row.get("status", "")).upper() != "OPEN":
            raise KeyError(f"Open order {client_order_id} tidak ditemukan atau sudah tidak aktif.")
        sym = str(ord_row["symbol"])
        b_mode = str(ord_row.get("broker_mode") or "PAPER_LOCAL")
        if b_mode != "PAPER_LOCAL" and b_mode == self.broker.mode:
            cancel_res = self.broker.cancel_exchange_order(
                symbol=sym,
                exchange_order_id=str(ord_row.get("exchange_order_id") or ""),
                client_order_id=client_order_id,
            )
            if cancel_res.get("already_filled"):
                promoted = self.promote_filled_open_order_sync(
                    ord_row,
                    fill_price=float(cancel_res.get("avg_price") or ord_row["limit_price"]),
                    filled_qty=float(cancel_res.get("filled_qty") or ord_row["qty"]),
                )
                return {"already_filled": True, "promoted": promoted}
        res = self._finalize_canceled_open_order_sync(ord_row, "CANCELED")
        self._exchange_balance_cache = None
        return res or {"canceled": True}

    async def cancel_open_order(self, client_order_id: str) -> dict[str, Any]:
        async with self._cycle_lock:
            res = await asyncio.to_thread(self.cancel_open_order_sync, client_order_id)
            if res.get("already_filled"):
                await self._broadcast("open_order_filled", res.get("promoted") or {})
            else:
                await self._broadcast("open_order_canceled", res)
            return res

    def modify_position_sync(
        self,
        symbol: str,
        stop_loss: float | None = None,
        take_profit: float | None = None,
        move_to_breakeven: bool = False,
    ) -> dict[str, Any]:
        """Update Stop-Loss / Take-Profit (or lock Break-Even) on an open position + exchange SL."""
        sym = normalize_instrument_symbol(symbol)
        pos = self.db.get_position(sym)
        if pos is None:
            raise KeyError(f"Tidak ada posisi aktif untuk {sym}.")

        pos_side = "SHORT" if str(pos.get("side", "LONG")).upper() == "SHORT" else "LONG"
        entry = float(pos["entry_price"])
        cur_sl = float(pos["stop_loss"])
        cur_tp = float(pos["take_profit"])
        mark = float(self.last_prices.get(sym) or entry)

        target_sl = float(stop_loss) if (stop_loss is not None and stop_loss > 0) else cur_sl
        target_tp = float(take_profit) if (take_profit is not None and take_profit > 0) else cur_tp

        if move_to_breakeven:
            fee_buf = float(self.risk_manager.params.fee_rate) * 2.2
            be_px = entry * (1.0 - fee_buf) if pos_side == "SHORT" else entry * (1.0 + fee_buf)
            if pos_side == "LONG" and mark <= be_px:
                raise ValueError(
                    f"Harga pasar (${mark:.4f}) belum melewati Break-Even + fee (${be_px:.4f})."
                )
            if pos_side == "SHORT" and mark >= be_px:
                raise ValueError(
                    f"Harga pasar (${mark:.4f}) belum turun melewati Break-Even + fee (${be_px:.4f})."
                )
            target_sl = round(be_px, 6)

        if pos_side == "LONG":
            if target_sl >= mark or target_tp <= mark:
                raise ValueError(
                    f"Untuk LONG, pastikan SL (${target_sl:.4f}) < Harga (${mark:.4f}) < TP (${target_tp:.4f})."
                )
        else:
            if target_sl <= mark or target_tp >= mark:
                raise ValueError(
                    f"Untuk SHORT, pastikan TP (${target_tp:.4f}) < Harga (${mark:.4f}) < SL (${target_sl:.4f})."
                )

        sl_changed = abs(target_sl - cur_sl) > 1e-9
        new_sl_order_id = str(pos.get("sl_order_id") or "")
        if (
            sl_changed
            and pos.get("broker_mode") == self.broker.mode
            and self.broker.mode != "PAPER_LOCAL"
            and self.broker.enable_exchange_native_sl_tp
        ):
            new_sl_order_id = self.broker.replace_stop_loss_order(
                symbol=sym,
                qty=float(pos["qty"]),
                new_stop_loss=target_sl,
                old_sl_order_id=new_sl_order_id,
                pos_side=pos_side,
            )

        notes = str(pos.get("notes") or "")
        if move_to_breakeven and "[BE✓]" not in notes:
            notes = f"{notes} [BE✓]".strip()

        updated = self.db.update_position_protection(
            symbol=sym,
            stop_loss=target_sl,
            take_profit=target_tp,
            sl_order_id=new_sl_order_id,
            notes=notes,
        )
        return {
            "symbol": sym,
            "side": pos_side,
            "stop_loss": round(target_sl, 6),
            "take_profit": round(target_tp, 6),
            "move_to_breakeven": bool(move_to_breakeven),
            "sl_order_id": new_sl_order_id,
            "position": updated,
            "summary": self.get_portfolio_summary(refresh_prices=False),
        }

    async def modify_position(
        self,
        symbol: str,
        stop_loss: float | None = None,
        take_profit: float | None = None,
        move_to_breakeven: bool = False,
    ) -> dict[str, Any]:
        """Thread/async-safe SL/TP modification & Break-Even lock serialized via _cycle_lock."""
        async with self._cycle_lock:
            res = await asyncio.to_thread(
                self.modify_position_sync, symbol, stop_loss, take_profit, move_to_breakeven
            )
            await self._broadcast("position_updated", res)
            return res

    async def _evaluate_ws_price_alerts(self, symbol: str, price: float) -> None:
        alerts = self.db.get_price_alerts(active_only=True, symbol=symbol)
        if not alerts:
            return
        for al in alerts:
            cond = str(al.get("condition", "ABOVE")).upper()
            target = float(al.get("target_price") or 0.0)
            if target <= 0:
                continue
            hit = (price <= target) if cond == "BELOW" else (price >= target)
            if not hit:
                continue
            triggered = self.db.mark_price_alert_triggered(int(al["id"]), price)
            if triggered is None:
                continue
            note_txt = str(al.get("note") or "").strip()
            msg_body = f"{symbol} menembus target {cond} ${target:,.4f} (harga aktual ${price:,.4f})."
            if note_txt:
                msg_body = f"{msg_body}\nCatatan: {note_txt}"
            asyncio.create_task(
                asyncio.to_thread(
                    self.notifier.send,
                    f"PRICE ALERT · {symbol}",
                    msg_body,
                    "warning",
                    [("Condition", f"{cond} ${target:,.4f}"), ("Live Price", f"${price:,.4f}")],
                )
            )
            await self._broadcast("price_alert_triggered", triggered)

    def get_exchange_balance_snapshot(self, force: bool = False) -> dict[str, Any]:
        """Return cached Testnet/Live exchange USDT & coin balances without slowing PAPER_LOCAL."""
        if self.broker.mode == "PAPER_LOCAL":
            return {"active": False, "mode": "PAPER_LOCAL", "connected": False}

        now = time.time()
        if not force and self._exchange_balance_cache is not None:
            ts, cached = self._exchange_balance_cache
            if (now - ts) < 30.0:
                return cached

        if self.market_data.offline_mode:
            snap = {
                "active": True,
                "mode": self.broker.mode,
                "exchange": self.broker.active_exchange_name,
                "market_type": self.broker.market_type,
                "connected": False,
                "usdt_free": 0.0,
                "usdt_total": 0.0,
                "balances": {},
                "error": "Offline mode",
            }
            self._exchange_balance_cache = (now, snap)
            return snap

        res = self.broker.test_testnet_connection()
        balances = res.get("balances") or {}
        usdt = balances.get("USDT") or {}
        snap = {
            "active": True,
            "mode": self.broker.mode,
            "exchange": res.get("exchange", self.broker.active_exchange_name),
            "market_type": res.get("market_type", self.broker.market_type),
            "connected": bool(res.get("connected")),
            "usdt_free": round(float(usdt.get("free", 0.0) or 0.0), 2),
            "usdt_total": round(float(usdt.get("total", 0.0) or 0.0), 2),
            "balances": balances,
            "fetched_at": utc_now_iso(),
            "error": res.get("error", ""),
        }
        self._exchange_balance_cache = (now, snap)
        return snap

    def sync_capital_from_exchange_sync(self) -> dict[str, Any]:
        """Align local ledger cash/capital with actual Testnet/Live USDT balance from exchange."""
        if self.broker.mode == "PAPER_LOCAL":
            raise ValueError("Sync Saldo Bursa hanya berlaku saat mode EXCHANGE_TESTNET atau EXCHANGE_LIVE.")
        snap = self.get_exchange_balance_snapshot(force=True)
        if not snap.get("connected"):
            raise ValueError(f"Gagal membaca saldo bursa: {snap.get('error') or 'tidak terhubung'}")
        usdt_free = float(snap.get("usdt_free", 0.0))
        usdt_total = float(snap.get("usdt_total", 0.0))
        if usdt_total <= 0.0:
            raise ValueError("Saldo USDT di akun bursa masih 0. Pastikan akun Testnet/Live memiliki saldo USDT.")
        open_pos = self.db.get_positions()
        if not open_pos:
            # Use tradable free USDT as the baseline when flat so locked/external UTA collateral
            # (e.g. Bybit total > free) never triggers a false daily-loss / drawdown circuit breaker.
            synced_cash = usdt_free if usdt_free > 0 else usdt_total
            self.db.update_account_state(
                initial_capital=synced_cash,
                cash=synced_cash,
                peak_equity=synced_cash,
                day_start_equity=synced_cash,
                day_start_date=utc_today_str(),
                consecutive_losses=0,
                loss_cooldown_until="",
            )
        else:
            open_margin_total = sum(
                float(p.get("margin_used", 0.0) or 0.0)
                for p in open_pos
                if p.get("broker_mode") == self.broker.mode
            )
            # On Futures / Bybit UTA, walletBalance/free often includes reserved isolated margin;
            # deduct open futures margin so equity = cash + positions_value never double-counts.
            if (
                self.broker.market_type == "futures"
                and open_margin_total > 0.0
                and abs(usdt_free - usdt_total) < max(1.0, open_margin_total * 0.25)
            ):
                synced_cash = max(0.0, usdt_total - open_margin_total)
            else:
                synced_cash = usdt_free if usdt_free > 0 else usdt_total

            old_state = self.db.get_account_state()
            old_eq = self._compute_equity(float(old_state.get("cash", 0.0) or 0.0), open_pos)
            new_eq = self._compute_equity(synced_cash, open_pos)
            eq_delta = new_eq - old_eq
            if abs(eq_delta) >= 0.01:
                old_init = float(old_state.get("initial_capital", new_eq) or new_eq)
                old_day = float(old_state.get("day_start_equity", new_eq) or new_eq)
                old_peak = float(old_state.get("peak_equity", new_eq) or new_eq)
                self.db.update_account_state(
                    initial_capital=max(1.0, old_init + eq_delta),
                    cash=synced_cash,
                    peak_equity=max(new_eq, old_peak + eq_delta),
                    day_start_equity=max(1.0, old_day + eq_delta),
                )
            else:
                self.db.update_account_state(cash=synced_cash)
        return {
            "synced": True,
            "usdt_free": round(usdt_free, 2),
            "usdt_total": round(usdt_total, 2),
            "open_positions_preserved": len(open_pos),
            "exchange_account": snap,
            "summary": self.get_portfolio_summary(refresh_prices=False),
        }

    def manual_close_position_sync(self, symbol: str, close_ratio: float = 1.0) -> dict[str, Any]:
        sym = normalize_instrument_symbol(symbol)
        pos = self.db.get_position(sym)
        if pos is None:
            raise KeyError(f"Tidak ada posisi aktif untuk {sym}.")
        price = self.market_data.fetch_ticker_price(sym)
        self.last_prices[sym] = price
        ratio = max(0.05, min(1.0, float(close_ratio or 1.0)))
        if ratio < 0.99:
            close_qty = float(pos["qty"]) * ratio
            rem_qty = float(pos["qty"]) - close_qty
            rem_notional = rem_qty * price * self._position_fx_rate(pos)
            # Only perform partial close if remaining position is safely above exchange dust/min notional
            if rem_qty > 1e-8 and rem_notional >= 5.0:
                return self._execute_partial_close_sync(
                    pos=pos,
                    close_qty=close_qty,
                    raw_exit_price=price,
                    new_stop_loss=float(pos["stop_loss"]),
                    reason="PARTIAL_MANUAL",
                    mark_tp1_hit=bool(pos.get("tp1_hit")),
                )
        return self._close_position_sync(pos, price, "MANUAL_CLOSE")

    async def manual_close_position(self, symbol: str, close_ratio: float = 1.0) -> dict[str, Any]:
        """Thread/async-safe manual position close serialized against trading cycles and WS fills."""
        async with self._cycle_lock:
            return await asyncio.to_thread(self.manual_close_position_sync, symbol, close_ratio)

    def _partial_close_tp1_sync(self, pos: dict[str, Any], pt: Any) -> dict[str, Any]:
        """Scale out Partial TP1 qty, update position SL to break-even, and log partial trade."""
        return self._execute_partial_close_sync(
            pos=pos,
            close_qty=float(pt.close_qty),
            raw_exit_price=float(pt.raw_exit_price),
            new_stop_loss=float(pt.new_stop_loss),
            reason="PARTIAL_TP1",
            mark_tp1_hit=True,
        )

    def _execute_partial_close_sync(
        self,
        pos: dict[str, Any],
        close_qty: float,
        raw_exit_price: float,
        new_stop_loss: float,
        *,
        reason: str = "PARTIAL_TP1",
        mark_tp1_hit: bool = True,
    ) -> dict[str, Any]:
        """Execute partial position exit, update SL order, and release proportional margin."""
        sym = pos["symbol"]
        pos_side = str(pos.get("side", "LONG")).upper()
        pos_lev = max(1, int(pos.get("leverage", 1) or 1))
        pos_liq = float(pos.get("liquidation_price", 0.0) or 0.0)
        total_qty = float(pos["qty"])
        close_qty = min(total_qty, max(1e-9, float(close_qty)))
        entry_price = float(pos["entry_price"])
        pos_fx = self._position_fx_rate(pos)
        expected_exit, expected_exit_fee, expected_slip = self.risk_manager.apply_exit_costs(
            raw_exit_price, close_qty, side=pos_side, fx_rate=pos_fx
        )

        pos_broker_mode = pos.get("broker_mode", "PAPER_LOCAL")
        new_sl_order_id = pos.get("sl_order_id", "")
        if pos_broker_mode in ("EXCHANGE_TESTNET", "EXCHANGE_LIVE") and self.broker.mode == pos_broker_mode:
            if new_sl_order_id:
                self.broker.cancel_protective_orders(sym, sl_order_id=new_sl_order_id)
                new_sl_order_id = ""
            fill = self.broker.execute_exit(
                pos_side=pos_side,  # type: ignore[arg-type]
                symbol=sym,
                qty=close_qty,
                raw_exit_price=raw_exit_price,
                expected_exit=expected_exit,
                expected_fee=expected_exit_fee,
                expected_slippage=expected_slip,
            )
            exit_price = fill.fill_price
            exit_fee = fill.fee
            exit_slip = fill.slippage_cost
            broker_mode = fill.broker_mode
            order_id = fill.exchange_order_id
            actual_close_qty = min(total_qty, max(0.0, float(fill.qty or close_qty)))
            actual_rem_qty = max(0.0, total_qty - actual_close_qty)
            if actual_rem_qty > 0:
                new_sl_order_id = self.broker.replace_stop_loss_order(
                    symbol=sym,
                    qty=actual_rem_qty,
                    new_stop_loss=float(new_stop_loss),
                    old_sl_order_id="",
                    pos_side=pos_side,
                )
        else:
            exit_price = expected_exit
            exit_fee = expected_exit_fee
            exit_slip = expected_slip
            broker_mode = "PAPER_LOCAL"
            order_id = ""
            actual_close_qty = close_qty
            actual_rem_qty = max(0.0, total_qty - actual_close_qty)

        total_margin = float(pos.get("margin_used", 0.0) or 0.0)
        if total_margin <= 0.0:
            total_margin = (total_qty * entry_price * pos_fx) / pos_lev
        close_frac = min(1.0, actual_close_qty / total_qty) if total_qty > 0 else 1.0
        margin_released = total_margin * close_frac
        remaining_margin = max(0.0, total_margin - margin_released)
        entry_fee = actual_close_qty * entry_price * pos_fx * self.risk_manager.params.fee_rate
        realized_pnl, realized_pnl_pct = self.risk_manager.compute_pnl(
            side=pos_side,
            entry_price=entry_price,
            exit_price=exit_price,
            qty=actual_close_qty,
            entry_fee=entry_fee,
            exit_fee=exit_fee,
            margin_used=margin_released,
            fx_rate=pos_fx,
        )

        state = self.db.get_account_state()
        self.db.update_account_state(cash=state["cash"] + margin_released + entry_fee + realized_pnl)
        new_extreme = (
            min(float(pos["highest_price"]), raw_exit_price)
            if pos_side == "SHORT"
            else max(float(pos["highest_price"]), raw_exit_price)
        )
        tag = "[TP1✓ BE]" if reason == "PARTIAL_TP1" else "[PARTIAL]"
        self.db.upsert_position(
            symbol=sym,
            qty=actual_rem_qty,
            entry_price=entry_price,
            stop_loss=float(new_stop_loss),
            take_profit=float(pos["take_profit"]),
            highest_price=new_extreme,
            atr_at_entry=float(pos["atr_at_entry"]),
            opened_at=pos["opened_at"],
            ai_log_id=pos.get("ai_log_id"),
            notes=f"{pos.get('notes', '')} {tag}".strip(),
            broker_mode=pos_broker_mode,
            exchange_order_id=pos.get("exchange_order_id", ""),
            tp1_price=float(pos.get("tp1_price", 0.0) or 0.0),
            tp1_hit=bool(mark_tp1_hit),
            initial_qty=float(pos.get("initial_qty") or pos["qty"]),
            sl_order_id=new_sl_order_id,
            tp_order_id=pos.get("tp_order_id", ""),
            client_order_id=pos.get("client_order_id", ""),
            side=pos_side,
            leverage=pos_lev,
            margin_used=remaining_margin,
            liquidation_price=pos_liq,
            strategy_id=str(pos.get("strategy_id") or "TREND_RIDER"),
            **self._pos_exec_meta(pos),
        )
        trade_id = self.db.insert_trade(
            symbol=sym,
            side=pos_side,
            qty=actual_close_qty,
            entry_price=entry_price,
            exit_price=exit_price,
            fee=entry_fee + exit_fee,
            slippage_cost=exit_slip,
            realized_pnl=realized_pnl,
            realized_pnl_pct=realized_pnl_pct,
            reason=reason,
            opened_at=pos["opened_at"],
            ai_log_id=pos.get("ai_log_id"),
            broker_mode=broker_mode,
            exchange_order_id=order_id,
            strategy_id=str(pos.get("strategy_id") or "TREND_RIDER"),
            **self._pos_exec_meta(pos),
        )
        self.notifier.notify_exit(
            symbol=sym,
            entry_price=entry_price,
            exit_price=exit_price,
            realized_pnl=realized_pnl,
            realized_pnl_pct=realized_pnl_pct,
            reason="PARTIAL_TP1_BREAKEVEN" if reason == "PARTIAL_TP1" else reason,
            broker_mode=broker_mode,
        )
        return {
            "trade_id": trade_id,
            "symbol": sym,
            "side": pos_side,
            "partial": True,
            "qty": round(actual_close_qty, 6),
            "remaining_qty": round(actual_rem_qty, 6),
            "new_stop_loss": round(float(new_stop_loss), 4),
            "entry_price": round(entry_price, 4),
            "exit_price": round(exit_price, 4),
            "realized_pnl": round(realized_pnl, 2),
            "realized_pnl_pct": round(realized_pnl_pct, 2),
            "reason": reason,
            "broker_mode": broker_mode,
        }

    def _close_position_sync(
        self,
        pos: dict[str, Any],
        raw_exit_price: float,
        reason: str,
        ai_log_id: int | None = None,
        skip_broker_exec: bool = False,
        external_order_id: str = "",
    ) -> dict[str, Any]:
        sym = pos["symbol"]
        pos_side = str(pos.get("side", "LONG")).upper()
        pos_lev = max(1, int(pos.get("leverage", 1) or 1))
        qty = float(pos["qty"])
        entry_price = float(pos["entry_price"])
        pos_fx = self._position_fx_rate(pos)
        expected_exit, expected_exit_fee, expected_slip = self.risk_manager.apply_exit_costs(
            raw_exit_price, qty, side=pos_side, fx_rate=pos_fx
        )

        # Match the broker mode that opened this position when possible
        pos_broker_mode = pos.get("broker_mode", "PAPER_LOCAL")
        if (
            not skip_broker_exec
            and pos_broker_mode in ("EXCHANGE_TESTNET", "EXCHANGE_LIVE")
            and self.broker.mode == pos_broker_mode
        ):
            fill = self.broker.execute_exit(
                pos_side=pos_side,  # type: ignore[arg-type]
                symbol=sym,
                qty=qty,
                raw_exit_price=raw_exit_price,
                expected_exit=expected_exit,
                expected_fee=expected_exit_fee,
                expected_slippage=expected_slip,
                sl_order_id=pos.get("sl_order_id", ""),
                tp_order_id=pos.get("tp_order_id", ""),
            )
            exit_price = fill.fill_price
            exit_fee = fill.fee
            exit_slip = fill.slippage_cost
            broker_mode = fill.broker_mode
            order_id = fill.exchange_order_id
        else:
            exit_price = raw_exit_price if skip_broker_exec else expected_exit
            exit_fee = expected_exit_fee
            exit_slip = 0.0 if skip_broker_exec else expected_slip
            broker_mode = pos_broker_mode if skip_broker_exec else "PAPER_LOCAL"
            order_id = external_order_id or ""

        margin_used = float(pos.get("margin_used", 0.0) or 0.0)
        if margin_used <= 0.0:
            margin_used = (qty * entry_price * pos_fx) / pos_lev
        entry_fee = qty * entry_price * pos_fx * self.risk_manager.params.fee_rate
        realized_pnl, realized_pnl_pct = self.risk_manager.compute_pnl(
            side=pos_side,
            entry_price=entry_price,
            exit_price=exit_price,
            qty=qty,
            entry_fee=entry_fee,
            exit_fee=exit_fee,
            margin_used=margin_used,
            fx_rate=pos_fx,
        )

        state = self.db.get_account_state()
        new_cash = state["cash"] + margin_used + entry_fee + realized_pnl
        self.db.delete_position(sym)
        self.db.update_account_state(cash=new_cash)
        self._record_trade_outcome_streak(realized_pnl)

        trade_id = self.db.insert_trade(
            symbol=sym,
            side=pos_side,
            qty=qty,
            entry_price=entry_price,
            exit_price=exit_price,
            fee=entry_fee + exit_fee,
            slippage_cost=exit_slip,
            realized_pnl=realized_pnl,
            realized_pnl_pct=realized_pnl_pct,
            reason=reason,
            opened_at=pos["opened_at"],
            ai_log_id=ai_log_id or pos.get("ai_log_id"),
            broker_mode=broker_mode,
            exchange_order_id=order_id,
            strategy_id=str(pos.get("strategy_id") or "TREND_RIDER"),
            **self._pos_exec_meta(pos),
        )
        self.notifier.notify_exit(
            symbol=sym,
            entry_price=entry_price,
            exit_price=exit_price,
            realized_pnl=realized_pnl,
            realized_pnl_pct=realized_pnl_pct,
            reason=reason,
            broker_mode=broker_mode,
        )
        return {
            "trade_id": trade_id,
            "symbol": sym,
            "side": pos_side,
            "qty": round(qty, 6),
            "entry_price": round(entry_price, 4),
            "exit_price": round(exit_price, 4),
            "realized_pnl": round(realized_pnl, 2),
            "realized_pnl_pct": round(realized_pnl_pct, 2),
            "reason": reason,
            "broker_mode": broker_mode,
            "exchange_order_id": order_id,
        }

    @staticmethod
    def _position_margin_and_upnl(
        pos: dict[str, Any], mark_price: float, fx_rate: float = 1.0
    ) -> tuple[float, float]:
        qty = float(pos["qty"])
        entry = float(pos["entry_price"])
        side = str(pos.get("side", "LONG")).upper()
        lev = max(1, int(pos.get("leverage", 1) or 1))
        fx = max(1e-9, float(fx_rate or 1.0))
        margin = float(pos.get("margin_used", 0.0) or 0.0)
        if margin <= 0.0:
            margin = (qty * entry * fx) / lev
        upnl = ((entry - mark_price) * qty * fx) if side == "SHORT" else ((mark_price - entry) * qty * fx)
        return margin, upnl

    @staticmethod
    def _pos_exec_meta(pos: dict[str, Any]) -> dict[str, Any]:
        return {
            "order_type": str(pos.get("order_type") or "MARKET"),
            "maker_filled": bool(pos.get("maker_filled", False)),
            "expected_price": float(pos.get("expected_price") or pos.get("entry_price") or 0.0),
            "spread_pct": float(pos.get("spread_pct") or 0.0),
        }

    def _compute_equity(self, cash: float, positions: list[dict[str, Any]]) -> float:
        pos_val = sum(
            sum(
                self._position_margin_and_upnl(
                    p,
                    self.last_prices.get(p["symbol"], p["entry_price"]),
                    fx_rate=self._position_fx_rate(p),
                )
            )
            for p in positions
        )
        reserved_open = sum(
            float(o.get("margin_reserved") or 0.0)
            for o in self.db.get_open_orders(status="OPEN")
        )
        return float(cash) + float(pos_val) + float(reserved_open)

    def _persist_quant_telemetry(self) -> None:
        try:
            self.db.save_quant_telemetry_state(
                self.funnel_tracker.export_state(),
                self.pipeline_tracker.export_state(),
            )
        except Exception:  # noqa: BLE001
            logger.debug("Failed persisting quant telemetry state", exc_info=True)

    def get_orderbook_snapshot(self, symbol: str, depth: int = 10) -> dict[str, Any]:
        """Return live WS L2 order book snapshot (instant if fresh) or fetch fallback."""
        sym = symbol.upper().strip()
        ws_ob = self.ws_stream.get_orderbook(sym, depth=depth)
        if ws_ob is not None and (ws_ob.get("bids") or ws_ob.get("asks")):
            self.latest_orderbooks[sym] = ws_ob
            return ws_ob
        ob = self.market_data.fetch_order_book(sym, depth=depth)
        self.latest_orderbooks[sym] = ob
        return ob

    def get_recent_trades_snapshot(self, symbol: str, limit: int = 40) -> list[dict[str, Any]]:
        """Return live WS public executions combined with REST/synthetic initial tape."""
        sym = symbol.upper().strip()
        n = max(5, min(50, int(limit or 40)))
        ws_tr = self.ws_stream.get_recent_trades(sym, limit=n)
        if len(ws_tr) >= min(n, 15):
            return ws_tr
        rest_tr = self.market_data.fetch_recent_trades(sym, limit=n)
        seen = {(str(t.get("id")), int(t.get("ts_ms") or 0)) for t in ws_tr}
        merged = list(ws_tr)
        for item in rest_tr:
            key = (str(item.get("id")), int(item.get("ts_ms") or 0))
            if key not in seen:
                merged.append(item)
                seen.add(key)
        merged.sort(key=lambda x: int(x.get("ts_ms") or 0), reverse=True)
        return merged[:n]

    def get_ticker_stats_snapshot(self, symbol: str) -> dict[str, Any]:
        """Return 24h market high/low/volume stats prioritizing live WS quote cache."""
        sym = symbol.upper().strip()
        ws_st = self.ws_stream.get_ticker_stats(sym) or {}
        if ws_st.get("high_24h") and ws_st.get("low_24h"):
            return {
                "symbol": sym,
                "last": ws_st.get("price"),
                "high_24h": ws_st.get("high_24h"),
                "low_24h": ws_st.get("low_24h"),
                "volume_24h_usd": ws_st.get("volume_24h_usd"),
                "change_24h_pct": ws_st.get("change_24h_pct"),
            }
        return self.market_data.fetch_ticker_stats(sym)

    def get_quant_telemetry(self, refresh_correlation: bool = False) -> dict[str, Any]:
        """Return live Decision Funnel, Pipeline Status, Strategy Crew, Correlation Matrix & Milestones."""
        state = self.db.get_account_state()
        positions = self.db.get_positions()
        trades = self.db.get_trades(limit=500)
        equity = self._compute_equity(state["cash"], positions)
        peak_equity = max(state["peak_equity"], equity)

        if refresh_correlation or not self.latest_correlations.get("available"):
            ohlcv_map: dict[str, Any] = dict(self._last_ohlcv_cache)
            for sym in self.config.watchlist_symbols:
                if sym not in ohlcv_map:
                    try:
                        ohlcv_map[sym] = self.market_data.fetch_ohlcv(
                            sym, timeframe=self.config.timeframe, limit=180, use_cache=True
                        )
                    except Exception:  # noqa: BLE001
                        continue
            self.latest_correlations = compute_watchlist_correlation_matrix(
                ohlcv_map, warn_threshold=self.config.max_pair_correlation
            )

        return {
            "funnel": self.funnel_tracker.to_dict(),
            "pipeline_status": self.pipeline_tracker.to_list(),
            "strategy_crew": build_crew_overview(
                trades=trades,
                open_positions=positions,
                latest_scans=self.latest_scans,
                enabled=self.config.enable_strategy_crew,
            ),
            "correlation_matrix": self.latest_correlations,
            "equity_milestones": compute_equity_milestones(
                initial_capital=state["initial_capital"],
                equity=equity,
                peak_equity=peak_equity,
                max_total_drawdown_pct=self.config.max_total_drawdown_pct,
            ),
            "macro_calendar": evaluate_macro_event_guard(
                enabled=self.config.enable_macro_calendar_guard,
                blackout_minutes=self.config.macro_blackout_minutes,
            ).to_dict(),
        }

    def get_portfolio_summary(self, refresh_prices: bool = False) -> dict[str, Any]:
        """Build complete portfolio status & v5 telemetry payload for the dashboard."""
        state = self.db.get_account_state()
        positions = self.db.get_positions()
        trades = self.db.get_trades(limit=500)

        enriched_positions: list[dict[str, Any]] = []
        positions_value = 0.0
        unrealized_pnl_total = 0.0

        for pos in positions:
            sym = pos["symbol"]
            if refresh_prices or sym not in self.last_prices:
                try:
                    self.last_prices[sym] = self.market_data.fetch_ticker_price(sym)
                except Exception:  # noqa: BLE001
                    self.last_prices.setdefault(sym, pos["entry_price"])
            mark = self.last_prices.get(sym, pos["entry_price"])
            margin, upnl = self._position_margin_and_upnl(pos, mark, fx_rate=self._position_fx_rate(pos))
            sym_spec = resolve_instrument(sym)
            val = margin + upnl
            upnl_pct = (upnl / margin * 100.0) if margin > 0 else 0.0
            positions_value += val
            unrealized_pnl_total += upnl
            enriched_positions.append(
                {
                    **pos,
                    "asset_class": sym_spec.asset_class,
                    "badge": sym_spec.badge,
                    "quote_currency": sym_spec.quote_currency,
                    "side": str(pos.get("side", "LONG")).upper(),
                    "leverage": max(1, int(pos.get("leverage", 1) or 1)),
                    "mark_price": round(mark, 4),
                    "market_value": round(val, 2),
                    "unrealized_pnl": round(upnl, 2),
                    "unrealized_pnl_pct": round(upnl_pct, 2),
                }
            )

        open_orders = self.db.get_open_orders(status="OPEN")
        price_alerts = self.db.get_price_alerts(active_only=False, limit=60)
        reserved_open = sum(float(o.get("margin_reserved") or 0.0) for o in open_orders)
        equity = state["cash"] + reserved_open + positions_value
        peak_equity = max(state["peak_equity"], equity)
        initial = state["initial_capital"]
        total_pnl = equity - initial
        total_pnl_pct = (total_pnl / initial * 100.0) if initial > 0 else 0.0
        daily_pnl = equity - state["day_start_equity"]
        daily_pnl_pct = (daily_pnl / state["day_start_equity"] * 100.0) if state["day_start_equity"] > 0 else 0.0
        drawdown_pct = ((peak_equity - equity) / peak_equity * 100.0) if peak_equity > 0 else 0.0

        wins = [t for t in trades if t["realized_pnl"] > 0]
        losses = [t for t in trades if t["realized_pnl"] <= 0]
        win_rate = (len(wins) / len(trades) * 100.0) if trades else 0.0
        realized_pnl_total = sum(t["realized_pnl"] for t in trades)
        gross_profit = sum(t["realized_pnl"] for t in wins)
        gross_loss = abs(sum(t["realized_pnl"] for t in losses))
        profit_factor = (gross_profit / gross_loss) if gross_loss > 0 else (gross_profit if gross_profit > 0 else 0.0)

        breaker_ok, breaker_msg = self.risk_manager.check_circuit_breakers(
            equity=equity,
            peak_equity=peak_equity,
            day_start_equity=state["day_start_equity"],
            kill_switch=state["kill_switch"],
        )
        cool_ok, cool_msg = self._check_loss_cooldown(state)
        if breaker_ok and not cool_ok:
            breaker_ok = False
            breaker_msg = cool_msg
        elif breaker_ok and self.stale_data_symbols:
            breaker_ok = False
            breaker_msg = f"Data pasar usang pada: {', '.join(self.stale_data_symbols)}."

        mode_label = (
            "PAPER_TRADING"
            if self.broker.mode == "PAPER_LOCAL"
            else f"LIVE ({self.broker.live_exchange.upper()})"
            if self.broker.mode == "EXCHANGE_LIVE"
            else f"TESTNET ({self.broker.testnet_exchange.upper()})"
        )

        return {
            "mode": mode_label,
            "execution_mode": self.broker.mode,
            "market_type": self.config.market_type,
            "enable_short_selling": self.config.enable_short_selling,
            "futures_leverage": self.config.futures_leverage,
            "labeling_mode": self.config.labeling_mode,
            "enable_alpha_features": self.config.enable_alpha_features,
            "enable_prob_calibration": self.config.enable_prob_calibration,
            "testnet_exchange": self.broker.testnet_exchange,
            "testnet_configured": self.broker.has_testnet_credentials,
            "live_trading_armed": self.broker.live_trading_armed,
            "live_exchange": self.broker.live_exchange,
            "live_configured": self.broker.has_live_credentials,
            "order_type": self.broker.order_type,
            "exchange_native_sl_tp": self.broker.enable_exchange_native_sl_tp,
            "ws_feed_connected": self.ws_stream.connected,
            "ws_feed_provider": self.ws_stream.active_provider,
            "user_ws_stream": self.user_ws_stream.status_dict(),
            "consecutive_losses": int(state.get("consecutive_losses", 0)),
            "loss_cooldown_until": str(state.get("loss_cooldown_until") or ""),
            "stale_data_symbols": list(self.stale_data_symbols),
            "last_reconciliation": self.last_reconciliation,
            "bot_running": state["bot_running"],
            "kill_switch": state["kill_switch"],
            "circuit_breaker_ok": breaker_ok,
            "circuit_breaker_message": breaker_msg,
            "gemini_live": self.gemini_validator.is_live_enabled,
            "gemini_model": self.gemini_validator.active_display_model,
            "ai_routing_strategy": self.gemini_validator.routing_strategy,
            "ai_providers": self.gemini_validator.get_providers_status(),
            "exchange_account": self.get_exchange_balance_snapshot(force=False),
            "ensemble_xgb_enabled": self.config.enable_ensemble_xgb,
            "regime_switching_enabled": self.config.enable_regime_switching,
            "derivatives_enabled": self.config.enable_derivatives_features,
            "auto_retrain_enabled": self.config.auto_retrain_enabled,
            "enable_auto_scanner": self.config.enable_auto_scanner,
            "enable_correlation_guard": self.config.enable_correlation_guard,
            "telegram_enabled": self.notifier.telegram_enabled,
            "telegram_bot_running": self.telegram_bot.running,
            "discord_enabled": self.notifier.discord_enabled,
            "exchange": self.config.exchange_id,
            "timeframe": self.config.timeframe,
            "poll_interval_seconds": int(self.config.poll_interval_seconds),
            "watchlist": self.config.watchlist_symbols,
            "initial_capital": round(initial, 2),
            "cash": round(state["cash"], 2),
            "positions_value": round(positions_value, 2),
            "equity": round(equity, 2),
            "peak_equity": round(peak_equity, 2),
            "total_pnl": round(total_pnl, 2),
            "total_pnl_pct": round(total_pnl_pct, 2),
            "daily_pnl": round(daily_pnl, 2),
            "daily_pnl_pct": round(daily_pnl_pct, 2),
            "unrealized_pnl": round(unrealized_pnl_total, 2),
            "realized_pnl": round(realized_pnl_total, 2),
            "drawdown_pct": round(drawdown_pct, 2),
            "open_positions_count": len(enriched_positions),
            "total_trades": len(trades),
            "win_rate_pct": round(win_rate, 2),
            "profit_factor": round(profit_factor, 3),
            "positions": enriched_positions,
            "open_orders": open_orders,
            "price_alerts": price_alerts,
            "reserved_open_margin": round(reserved_open, 2),
            "latest_scans": list(self.latest_scans.values()),
            "latest_derivatives": self.latest_derivatives,
            "quant_telemetry": {
                "funnel": self.funnel_tracker.to_dict(),
                "pipeline_status": self.pipeline_tracker.to_list(),
                "strategy_crew": build_crew_overview(
                    trades=trades,
                    open_positions=positions,
                    latest_scans=self.latest_scans,
                    enabled=self.config.enable_strategy_crew,
                ),
                "equity_milestones": compute_equity_milestones(
                    initial_capital=initial,
                    equity=equity,
                    peak_equity=peak_equity,
                    max_total_drawdown_pct=self.config.max_total_drawdown_pct,
                ),
                "macro_calendar": evaluate_macro_event_guard(
                    enabled=self.config.enable_macro_calendar_guard,
                    blackout_minutes=self.config.macro_blackout_minutes,
                ).to_dict(),
            },
            "last_cycle_at": self.last_cycle_at,
            "last_error": self.last_error,
        }

    async def _broadcast(self, event_type: str, payload: dict[str, Any]) -> None:
        if self._on_update is not None:
            try:
                await self._on_update({"type": event_type, "data": payload})
            except Exception:  # noqa: BLE001
                logger.debug("WebSocket broadcast callback failed", exc_info=True)
