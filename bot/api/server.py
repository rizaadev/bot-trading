"""FastAPI backend serving REST endpoints, WebSocket stream, and the Octaviq v7.3 dashboard."""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from typing import Any

import pandas as pd
from fastapi import Body, FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from bot.ai.gemini_validator import GeminiTradeValidator
from bot.analytics.evaluator import (
    compute_ai_veto_scorecard,
    compute_trade_analytics,
    export_ai_logs_csv,
    export_equity_csv,
    export_trades_csv,
    export_weekly_journal_markdown,
)
from bot.api.schemas import (
    AnalyzeRequest,
    BacktestRequest,
    CycleRequest,
    KillSwitchRequest,
    LoginRequest,
    ManualCloseRequest,
    ManualEntryRequest,
    ModifyPositionRequest,
    OptimizerRequest,
    PasswordChangeRequest,
    PortfolioBacktestRequest,
    PriceAlertRequest,
    ResetAccountRequest,
    ScannerRunRequest,
    SettingsUpdateRequest,
    TrainRequest,
)
from bot.broker.execution import ExecutionBroker
from bot.config import (
    DEPRECATED_MODEL_PREFIXES,
    PROJECT_ROOT,
    BotConfig,
    load_config,
    persist_env_value,
)
from bot.data.derivatives import DerivativesDataService
from bot.data.instruments import INSTRUMENT_PRESETS, normalize_instrument_symbol, resolve_instrument
from bot.data.market_data import TIMEFRAME_MS, MarketDataService
from bot.data.news_feed import NewsFeedService
from bot.database import Database
from bot.engine.backtester import run_walk_forward_backtest
from bot.engine.paper_trader import PaperTradingEngine
from bot.engine.quant_lab import run_portfolio_backtest, run_walk_forward_optimizer
from bot.features.indicators import build_feature_frame, merge_btc_context_causal, summarize_latest_technicals
from bot.ml.drift_monitor import ModelDriftMonitor
from bot.ml.model import SignalModelManager
from bot.ml.regime import detect_regime_from_row
from bot.notifications.notifier import NotificationService
from bot.quant.macro_calendar import evaluate_macro_event_guard
from bot.risk.risk_manager import RiskManager, RiskParams
from bot.security.auth import (
    SESSION_COOKIE_NAME,
    AuthManager,
    hash_password,
    verify_password,
)

logger = logging.getLogger(__name__)
WEB_DIR = PROJECT_ROOT / "web"

SECRET_ENV_FIELDS = {
    "gemini_api_key": "GEMINI_API_KEY",
    "deepseek_api_key": "DEEPSEEK_API_KEY",
    "anthropic_api_key": "ANTHROPIC_API_KEY",
    "groq_api_key": "GROQ_API_KEY",
    "openrouter_api_key": "OPENROUTER_API_KEY",
    "openai_api_key": "OPENAI_API_KEY",
    "testnet_api_key": "TESTNET_API_KEY",
    "testnet_api_secret": "TESTNET_API_SECRET",
    "live_api_key": "LIVE_API_KEY",
    "live_api_secret": "LIVE_API_SECRET",
    "telegram_bot_token": "TELEGRAM_BOT_TOKEN",
    "discord_webhook_url": "DISCORD_WEBHOOK_URL",
}

ENV_ONLY_LOCKED_FIELDS = {
    "live_trading_armed",
    "auth_enabled",
    "auth_username",
    "auth_password_hash",
    "auth_secret_key",
}

PUBLIC_API_PATHS = {
    "/api/health",
    "/api/auth/login",
    "/api/auth/logout",
    "/api/auth/me",
}


class WebSocketManager:
    """Broadcasts live trading state events to connected dashboard tabs."""

    def __init__(self) -> None:
        self._connections: set[WebSocket] = set()

    async def connect(self, websocket: WebSocket) -> None:
        await websocket.accept()
        self._connections.add(websocket)

    def disconnect(self, websocket: WebSocket) -> None:
        self._connections.discard(websocket)

    async def broadcast(self, message: dict[str, Any]) -> None:
        stale: list[WebSocket] = []
        for ws in list(self._connections):
            try:
                await ws.send_json(message)
            except Exception:  # noqa: BLE001
                stale.append(ws)
        for ws in stale:
            self._connections.discard(ws)

    async def close_all(self, code: int = 4401, reason: str = "Session revoked") -> None:
        for ws in list(self._connections):
            try:
                await ws.close(code=code, reason=reason)
            except Exception:  # noqa: BLE001
                pass
            self._connections.discard(ws)


def _normalize_symbol(raw: str) -> str:
    return normalize_instrument_symbol(raw)


def _apply_persisted_runtime_settings(config: BotConfig, db: Database) -> None:
    saved = db.get_runtime_settings()
    if not saved:
        return
    for key, val in saved.items():
        if key in SECRET_ENV_FIELDS or key in ENV_ONLY_LOCKED_FIELDS:
            continue
        if key == "watchlist" and isinstance(val, list):
            config.watchlist = ",".join(str(s).strip().upper() for s in val if str(s).strip())
        elif hasattr(config, key):
            try:
                setattr(config, key, val)
            except Exception:  # noqa: BLE001
                continue


def create_app(
    config: BotConfig | None = None,
    offline_mode: bool = False,
    gemini_client: Any | None = None,
    testnet_client: Any | None = None,
    notifier_http_client: Any | None = None,
    auth_enabled: bool | None = None,
) -> FastAPI:
    """Construct the FastAPI application with all Octaviq v7.3 Production services wired together."""
    cfg = config or load_config()
    cfg.ensure_dirs()

    db = Database(cfg.db_path, initial_capital=cfg.initial_capital)
    _apply_persisted_runtime_settings(cfg, db)

    effective_auth = (
        bool(auth_enabled)
        if auth_enabled is not None
        else (not offline_mode and bool(cfg.auth_enabled and cfg.auth_username and cfg.auth_password_hash))
    )
    auth_manager = AuthManager(
        enabled=effective_auth,
        username=cfg.auth_username,
        password_hash=cfg.auth_password_hash,
        secret_key=cfg.auth_secret_key,
        session_ttl_sec=cfg.auth_session_ttl_hours * 3600,
    )

    ws_manager = WebSocketManager()
    market_data = MarketDataService(db=db, exchange_id=cfg.exchange_id, offline_mode=offline_mode)
    derivatives_service = DerivativesDataService(db=db, offline_mode=offline_mode)
    news_feed = NewsFeedService(offline_mode=offline_mode)
    model_manager = SignalModelManager(
        models_dir=cfg.models_dir,
        horizon_bars=cfg.horizon_bars,
        target_return_pct=cfg.target_return_pct,
        buy_prob_threshold=cfg.buy_prob_threshold,
        sell_prob_threshold=cfg.sell_prob_threshold,
        enable_ensemble_xgb=cfg.enable_ensemble_xgb,
        lgbm_weight=cfg.lgbm_weight,
        enable_regime_switching=cfg.enable_regime_switching,
        labeling_mode=cfg.labeling_mode,
        enable_alpha_features=cfg.enable_alpha_features,
        enable_prob_calibration=cfg.enable_prob_calibration,
        tp_atr_mult=cfg.atr_tp_mult,
        sl_atr_mult=cfg.atr_sl_mult,
    )
    drift_monitor = ModelDriftMonitor(
        db=db,
        retrain_interval_days=cfg.retrain_interval_days,
        drift_accuracy_drop_pct=cfg.drift_accuracy_drop_pct,
        min_evaluated_predictions=cfg.drift_min_evaluated_predictions,
    )
    gemini_validator = GeminiTradeValidator(
        api_key=cfg.effective_gemini_key(),
        model_name=cfg.gemini_model,
        enable_google_search=cfg.enable_google_search,
        cooldown_sec=cfg.validation_cooldown_sec,
        client=gemini_client,
        routing_strategy=cfg.ai_routing_strategy,
        provider_order=cfg.ai_provider_order_list,
        deepseek_api_key=cfg.effective_deepseek_key(),
        deepseek_model=cfg.deepseek_model,
        anthropic_api_key=cfg.effective_anthropic_key(),
        anthropic_model=cfg.anthropic_model,
        groq_api_key=cfg.effective_groq_key(),
        groq_model=cfg.groq_model,
        openrouter_api_key=cfg.effective_openrouter_key(),
        openrouter_model=cfg.openrouter_model,
        openai_api_key=cfg.effective_openai_key(),
        openai_model=cfg.openai_model,
        openai_base_url=cfg.openai_base_url,
    )
    notifier = NotificationService(
        telegram_bot_token=cfg.effective_telegram_token(),
        telegram_chat_id=cfg.effective_telegram_chat_id(),
        discord_webhook_url=cfg.effective_discord_webhook(),
        notify_on_trade=cfg.notify_on_trade,
        notify_on_veto=cfg.notify_on_veto,
        notify_on_risk_alert=cfg.notify_on_risk_alert,
        notify_daily_summary=cfg.notify_daily_summary,
        http_client=notifier_http_client,
    )
    broker = ExecutionBroker(
        mode=cfg.execution_mode,
        testnet_exchange=cfg.testnet_exchange,
        api_key=cfg.effective_testnet_key(),
        api_secret=cfg.effective_testnet_secret(),
        fee_rate=cfg.fee_rate,
        injected_client=testnet_client,
        live_trading_armed=cfg.live_trading_armed,
        live_exchange=cfg.live_exchange,
        live_api_key=cfg.effective_live_key(),
        live_api_secret=cfg.effective_live_secret(),
        live_max_order_usd=cfg.live_max_order_usd,
        live_max_total_exposure_usd=cfg.live_max_total_exposure_usd,
        order_type=cfg.order_type,
        enable_exchange_native_sl_tp=cfg.enable_exchange_native_sl_tp,
        max_spread_pct=cfg.max_spread_pct,
        market_type=cfg.market_type,
        futures_leverage=cfg.futures_leverage,
    )
    risk_manager = RiskManager(
        RiskParams(
            risk_per_trade_pct=cfg.risk_per_trade_pct,
            max_position_pct=cfg.max_position_pct,
            max_open_positions=cfg.max_open_positions,
            atr_sl_mult=cfg.atr_sl_mult,
            atr_tp_mult=cfg.atr_tp_mult,
            enable_partial_tp=cfg.enable_partial_tp,
            partial_tp_ratio=cfg.partial_tp_ratio,
            atr_tp1_mult=cfg.atr_tp1_mult,
            move_sl_to_breakeven_on_tp1=cfg.move_sl_to_breakeven_on_tp1,
            trailing_stop_enabled=cfg.trailing_stop_enabled,
            trailing_stop_atr_mult=cfg.trailing_stop_atr_mult,
            max_daily_loss_pct=cfg.max_daily_loss_pct,
            max_total_drawdown_pct=cfg.max_total_drawdown_pct,
            fee_rate=cfg.fee_rate,
            slippage_rate=cfg.slippage_rate,
            market_type=cfg.market_type,
            enable_short_selling=cfg.enable_short_selling,
            leverage=cfg.futures_leverage,
            enable_correlation_guard=cfg.enable_correlation_guard,
            max_pair_correlation=cfg.max_pair_correlation,
            max_portfolio_heat_pct=cfg.max_portfolio_heat_pct,
            enable_ev_gate=cfg.enable_ev_gate,
            min_ev_edge_pct=cfg.min_ev_edge_pct,
            enable_kelly_sizing=cfg.enable_kelly_sizing,
            kelly_fraction=cfg.kelly_fraction,
        )
    )
    engine = PaperTradingEngine(
        config=cfg,
        db=db,
        market_data=market_data,
        news_feed=news_feed,
        model_manager=model_manager,
        gemini_validator=gemini_validator,
        risk_manager=risk_manager,
        on_update=ws_manager.broadcast,
        derivatives_service=derivatives_service,
        drift_monitor=drift_monitor,
        notifier=notifier,
        broker=broker,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        await engine.start_services()
        yield
        await engine.shutdown()

    app = FastAPI(
        title="Octaviq v7.3 — Production Hybrid AI Crypto Trading Terminal",
        version="7.3.0",
        description="Dynamic Scanner, Correlation Guard, Smart Maker, Perpetual Futures & 2-Way Telegram",
        lifespan=lifespan,
    )
    app.state.config = cfg
    app.state.auth = auth_manager
    app.state.db = db
    app.state.market_data = market_data
    app.state.derivatives_service = derivatives_service
    app.state.news_feed = news_feed
    app.state.model_manager = model_manager
    app.state.drift_monitor = drift_monitor
    app.state.gemini_validator = gemini_validator
    app.state.notifier = notifier
    app.state.broker = broker
    app.state.risk_manager = risk_manager
    app.state.engine = engine
    app.state.ws_manager = ws_manager

    @app.middleware("http")
    async def auth_enforcement_middleware(request: Request, call_next):
        path = request.url.path
        if auth_manager.is_enforced and path.startswith("/api/") and path not in PUBLIC_API_PATHS:
            token = auth_manager.extract_token_from_headers_and_cookies(
                request.headers, request.cookies, allow_query_token=False
            )
            if auth_manager.verify_token(token) is None:
                return JSONResponse(
                    status_code=401,
                    content={"detail": "Autentikasi operator diperlukan. Silakan login."},
                )
            # Same-origin CSRF guard on cookie-authenticated mutating requests
            if request.method in ("POST", "PUT", "PATCH", "DELETE") and not (
                request.headers.get("authorization") or request.headers.get("Authorization")
            ):
                origin = (request.headers.get("origin") or "").strip()
                host = (request.headers.get("host") or "").strip()
                if origin and host:
                    from urllib.parse import urlparse
                    parsed = urlparse(origin)
                    if parsed.netloc and parsed.netloc.lower() != host.lower():
                        return JSONResponse(
                            status_code=403,
                            content={"detail": "Cross-origin mutating request ditolak."},
                        )
        response = await call_next(request)
        if path == "/" or path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-cache, must-revalidate"
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        return response

    static_dir = WEB_DIR / "static"
    if static_dir.exists():
        app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

    @app.get("/", include_in_schema=False)
    async def index() -> FileResponse:
        index_file = WEB_DIR / "index.html"
        if not index_file.exists():
            raise HTTPException(status_code=404, detail="Dashboard UI belum tersedia.")
        return FileResponse(str(index_file))

    @app.get("/api/auth/me")
    async def auth_me(request: Request) -> dict[str, Any]:
        if not auth_manager.is_enforced:
            return {
                "authenticated": True,
                "auth_enabled": False,
                "username": auth_manager.username or "operator",
            }
        token = auth_manager.extract_token_from_headers_and_cookies(
            request.headers, request.cookies, allow_query_token=False
        )
        payload = auth_manager.verify_token(token)
        return {
            "authenticated": payload is not None,
            "auth_enabled": True,
            "username": payload.get("sub") if payload else None,
        }

    @app.post("/api/auth/login")
    async def auth_login(req: LoginRequest, request: Request) -> JSONResponse:
        client_ip = request.client.host if request.client else "127.0.0.1"
        if client_ip in ("127.0.0.1", "::1"):
            fwd = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
            if fwd:
                client_ip = fwd
        res = auth_manager.authenticate(req.username, req.password, client_ip=client_ip)
        if res.status == "LOCKED":
            return JSONResponse(
                status_code=429,
                content={"detail": res.message, "retry_after_sec": res.retry_after_sec},
                headers={"Retry-After": str(res.retry_after_sec)},
            )
        if not res.ok:
            return JSONResponse(status_code=401, content={"detail": res.message})

        resp = JSONResponse(
            status_code=200,
            content={
                "authenticated": True,
                "username": auth_manager.username or req.username,
                "token": res.token,
                "expires_at": res.expires_at,
                "message": res.message,
            },
        )
        if res.token:
            is_https = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
            resp.set_cookie(
                key=SESSION_COOKIE_NAME,
                value=res.token,
                max_age=auth_manager.session_ttl_sec,
                httponly=True,
                samesite="lax",
                secure=is_https,
                path="/",
            )
        return resp

    @app.post("/api/auth/logout")
    async def auth_logout() -> JSONResponse:
        resp = JSONResponse(status_code=200, content={"authenticated": False, "message": "Sesi ditutup."})
        resp.delete_cookie(key=SESSION_COOKIE_NAME, path="/")
        return resp

    @app.put("/api/auth/password")
    async def auth_change_password(req: PasswordChangeRequest, request: Request) -> JSONResponse:
        if auth_manager.is_enforced and not verify_password(req.current_password, auth_manager.password_hash):
            return JSONResponse(status_code=400, content={"detail": "Password saat ini tidak cocok."})
        try:
            new_hash = hash_password(req.new_password)
        except ValueError as exc:
            return JSONResponse(status_code=400, content={"detail": str(exc)})

        cfg.auth_password_hash = new_hash
        auth_manager.reconfigure(password_hash=new_hash)
        if not offline_mode:
            persist_env_value("AUTH_PASSWORD_HASH", new_hash)
        await ws_manager.close_all(code=4401, reason="Password changed")

        new_token, exp = auth_manager.create_token(auth_manager.username)
        resp = JSONResponse(
            status_code=200,
            content={
                "updated": True,
                "username": auth_manager.username,
                "token": new_token,
                "expires_at": exp,
                "message": "Password diperbarui dan seluruh sesi lama telah dicabut.",
            },
        )
        is_https = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
        resp.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=new_token,
            max_age=auth_manager.session_ttl_sec,
            httponly=True,
            samesite="lax",
            secure=is_https,
            path="/",
        )
        return resp

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "version": "7.3",
            "auth_enabled": auth_manager.is_enforced,
            "mode": (
                "PAPER_TRADING"
                if broker.mode == "PAPER_LOCAL"
                else "EXCHANGE_LIVE"
                if broker.mode == "EXCHANGE_LIVE"
                else "EXCHANGE_TESTNET"
            ),
            "execution_mode": broker.mode,
            "market_type": cfg.market_type,
            "live_trading_armed": broker.live_trading_armed,
            "gemini_live": gemini_validator.is_live_enabled,
            "ws_feed_connected": engine.ws_stream.connected,
            "user_ws_connected": engine.user_ws_stream.connected,
            "telegram_enabled": notifier.telegram_enabled,
            "telegram_bot_running": engine.telegram_bot.running,
            "discord_enabled": notifier.discord_enabled,
        }

    @app.get("/api/status")
    async def get_status(refresh: bool = Query(default=False)) -> dict[str, Any]:
        return await asyncio.to_thread(engine.get_portfolio_summary, refresh)

    @app.get("/api/derivatives")
    async def get_derivatives(symbol: str = Query(default="BTC/USDT")) -> dict[str, Any]:
        sym = _normalize_symbol(symbol)
        return await asyncio.to_thread(derivatives_service.fetch_live_snapshot, sym, cfg.timeframe)

    @app.get("/api/market/orderbook")
    async def get_market_orderbook(
        symbol: str = Query(default="BTC/USDT"),
        depth: int = Query(default=10, ge=3, le=25),
    ) -> dict[str, Any]:
        sym = _normalize_symbol(symbol)
        return await asyncio.to_thread(engine.get_orderbook_snapshot, sym, depth)

    @app.get("/api/market/trades")
    async def get_market_recent_trades(
        symbol: str = Query(default="BTC/USDT"),
        limit: int = Query(default=40, ge=5, le=50),
    ) -> dict[str, Any]:
        sym = _normalize_symbol(symbol)
        trades = await asyncio.to_thread(engine.get_recent_trades_snapshot, sym, limit)
        return {"symbol": sym, "trades": trades}

    @app.get("/api/quant/telemetry")
    async def get_quant_telemetry(refresh_correlation: bool = Query(default=False)) -> dict[str, Any]:
        return await asyncio.to_thread(engine.get_quant_telemetry, refresh_correlation)

    @app.get("/api/instruments/presets")
    async def get_instrument_presets() -> dict[str, Any]:
        return {"presets": INSTRUMENT_PRESETS}

    @app.get("/api/instruments/resolve")
    async def resolve_instrument_endpoint(symbol: str = Query(default="BTC/USDT")) -> dict[str, Any]:
        spec = resolve_instrument(symbol)
        return spec.to_dict()

    @app.get("/api/macro/calendar")
    async def get_macro_calendar(symbol: str | None = Query(default=None)) -> dict[str, Any]:
        sym = _normalize_symbol(symbol) if symbol else None
        return evaluate_macro_event_guard(
            symbol=sym,
            enabled=cfg.enable_macro_calendar_guard,
            blackout_minutes=cfg.macro_blackout_minutes,
        ).to_dict()

    @app.get("/api/market")
    async def get_market_chart(
        symbol: str = Query(default="BTC/USDT"),
        timeframe: str | None = Query(default=None),
        limit: int = Query(default=300, ge=80, le=1500),
    ) -> dict[str, Any]:
        sym = _normalize_symbol(symbol)
        tf = timeframe or cfg.timeframe
        if tf not in TIMEFRAME_MS:
            raise HTTPException(status_code=400, detail=f"Timeframe tidak didukung: {tf}")
        engine.ws_stream.set_focus_symbol(sym)
        try:
            raw_df = await asyncio.to_thread(market_data.fetch_ohlcv, sym, tf, limit, True, False)
            enriched_df = await asyncio.to_thread(
                derivatives_service.enrich_ohlcv,
                raw_df,
                sym,
                tf,
                cfg.enable_derivatives_features,
            )
            featured = await asyncio.to_thread(build_feature_frame, enriched_df)
            deriv_snap = await asyncio.to_thread(derivatives_service.fetch_live_snapshot, sym, tf)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=502, detail=str(exc)) from exc

        candles = [
            {
                "time": int(r.timestamp // 1000),
                "open": round(float(r.open), 6),
                "high": round(float(r.high), 6),
                "low": round(float(r.low), 6),
                "close": round(float(r.close), 6),
                "volume": round(float(r.volume), 4),
            }
            for r in featured.itertuples(index=False)
        ]
        ema21 = [
            {"time": int(r.timestamp // 1000), "value": round(float(r.ema_21), 6)}
            for r in featured.itertuples(index=False)
            if pd.notna(r.ema_21)
        ]
        ema50 = [
            {"time": int(r.timestamp // 1000), "value": round(float(r.ema_50), 6)}
            for r in featured.itertuples(index=False)
            if pd.notna(r.ema_50)
        ]
        bb_upper = [
            {"time": int(r.timestamp // 1000), "value": round(float(r.bb_upper), 6)}
            for r in featured.itertuples(index=False)
            if pd.notna(r.bb_upper)
        ]
        bb_lower = [
            {"time": int(r.timestamp // 1000), "value": round(float(r.bb_lower), 6)}
            for r in featured.itertuples(index=False)
            if pd.notna(r.bb_lower)
        ]

        # Session / rolling VWAP and RSI(14) overlays for Pro Charting
        vwap_series: list[dict[str, Any]] = []
        rsi14_series: list[dict[str, Any]] = []
        if not featured.empty:
            typ_px = (
                featured["high"].astype(float)
                + featured["low"].astype(float)
                + featured["close"].astype(float)
            ) / 3.0
            vols = featured["volume"].astype(float).clip(lower=0.0)
            tpv = typ_px * vols
            if TIMEFRAME_MS.get(tf, 3_600_000) < 14_400_000:
                utc_days = pd.to_datetime(featured["timestamp"], unit="ms", utc=True).dt.floor("D")
                cum_tpv = tpv.groupby(utc_days).cumsum()
                cum_vol = vols.groupby(utc_days).cumsum()
            else:
                cum_tpv = tpv.rolling(20, min_periods=1).sum()
                cum_vol = vols.rolling(20, min_periods=1).sum()
            vwap_vals = cum_tpv / cum_vol.replace(0.0, float("nan"))
            for ts_ms, v_val, r_val in zip(
                featured["timestamp"],
                vwap_vals,
                featured.get("rsi_14_raw", pd.Series(dtype=float)),
            ):
                t_sec = int(int(ts_ms) // 1000)
                if pd.notna(v_val):
                    vwap_series.append({"time": t_sec, "value": round(float(v_val), 6)})
                if pd.notna(r_val):
                    rsi14_series.append({"time": t_sec, "value": round(float(r_val), 2)})

        trades = db.get_trades(limit=50, symbol=sym)
        pos = db.get_position(sym)
        markers: list[dict[str, Any]] = []
        if candles:
            min_t = candles[0]["time"]
            for t in trades:
                try:
                    t_open = int(pd.Timestamp(t["opened_at"]).timestamp())
                    t_close = int(pd.Timestamp(t["closed_at"]).timestamp())
                    t_side = str(t.get("side", "LONG")).upper()
                    is_t_short = t_side == "SHORT"
                    if t_open >= min_t:
                        markers.append(
                            {
                                "time": t_open,
                                "position": "aboveBar" if is_t_short else "belowBar",
                                "color": "#ea4359" if is_t_short else "#10b981",
                                "shape": "arrowDown" if is_t_short else "arrowUp",
                                "text": f"{'SHORT' if is_t_short else 'BUY'} @{t['entry_price']:.2f}",
                            }
                        )
                    if t_close >= min_t:
                        markers.append(
                            {
                                "time": t_close,
                                "position": "belowBar" if is_t_short else "aboveBar",
                                "color": "#EA4359" if t["realized_pnl"] < 0 else "#5B9BF8",
                                "shape": "arrowUp" if is_t_short else "arrowDown",
                                "text": f"{t['reason']} ({t['realized_pnl_pct']:+.1f}%)",
                            }
                        )
                except Exception:  # noqa: BLE001
                    continue
            if pos:
                try:
                    t_open = int(pd.Timestamp(pos["opened_at"]).timestamp())
                    p_side = str(pos.get("side", "LONG")).upper()
                    is_p_short = p_side == "SHORT"
                    if t_open >= min_t:
                        markers.append(
                            {
                                "time": t_open,
                                "position": "aboveBar" if is_p_short else "belowBar",
                                "color": "#ea4359" if is_p_short else "#10b981",
                                "shape": "arrowDown" if is_p_short else "arrowUp",
                                "text": f"OPEN {p_side} @{pos['entry_price']:.2f}",
                            }
                        )
                except Exception:  # noqa: BLE001
                    pass
        markers.sort(key=lambda m: m["time"])
        regime, trend_score, mr_score = detect_regime_from_row(featured.iloc[-1].to_dict())

        return {
            "symbol": sym,
            "instrument": resolve_instrument(sym).to_dict(),
            "timeframe": tf,
            "candles": candles,
            "ema21": ema21,
            "ema50": ema50,
            "bbUpper": bb_upper,
            "bbLower": bb_lower,
            "vwap": vwap_series,
            "rsi14": rsi14_series,
            "markers": markers,
            "technicals": summarize_latest_technicals(featured),
            "derivatives": deriv_snap,
            "regime": {
                "current": regime,
                "trend_score": trend_score,
                "mean_rev_score": mr_score,
            },
            "latest_scan": engine.latest_scans.get(sym),
            "orderbook": await asyncio.to_thread(engine.get_orderbook_snapshot, sym, 10),
            "recent_trades": await asyncio.to_thread(engine.get_recent_trades_snapshot, sym, 30),
            "ticker_24h": await asyncio.to_thread(engine.get_ticker_stats_snapshot, sym),
            "position": pos,
            "open_orders": db.get_open_orders(status="OPEN", symbol=sym),
            "alerts": db.get_price_alerts(active_only=True, symbol=sym),
        }

    @app.get("/api/positions")
    async def list_positions() -> dict[str, Any]:
        summary = await asyncio.to_thread(engine.get_portfolio_summary, False)
        return {"positions": summary["positions"]}

    @app.post("/api/positions/open")
    async def open_position_manual(req: ManualEntryRequest) -> dict[str, Any]:
        sym = _normalize_symbol(req.symbol)
        try:
            res = await engine.manual_open_position(
                symbol=sym,
                side=req.side,
                size_multiplier=req.size_multiplier,
                dry_run=req.dry_run,
                note=req.note,
                order_mode=req.order_mode,
                limit_price=req.limit_price,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        return res

    @app.post("/api/positions/{symbol:path}/close")
    async def close_position(symbol: str, req: ManualCloseRequest | None = Body(default=None)) -> dict[str, Any]:
        sym = _normalize_symbol(symbol)
        ratio = float(req.close_ratio) if req is not None else 1.0
        try:
            trade = await engine.manual_close_position(sym, close_ratio=ratio)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=400, detail=f"Gagal menutup {sym}: {exc}") from exc
        summary = await asyncio.to_thread(engine.get_portfolio_summary, False)
        await ws_manager.broadcast({"type": "position_closed", "data": {"symbol": sym, "trade": trade, "summary": summary}})
        return {"trade": trade, "summary": summary}

    @app.patch("/api/positions/{symbol:path}")
    async def modify_position_endpoint(symbol: str, req: ModifyPositionRequest) -> dict[str, Any]:
        sym = _normalize_symbol(symbol)
        try:
            res = await engine.modify_position(
                sym,
                stop_loss=req.stop_loss,
                take_profit=req.take_profit,
                move_to_breakeven=req.move_to_breakeven,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        return res

    @app.get("/api/orders")
    async def list_open_orders(status: str = Query(default="OPEN")) -> dict[str, Any]:
        clean = None if str(status).upper() == "ALL" else str(status).upper()
        return {"orders": db.get_open_orders(status=clean)}

    @app.delete("/api/orders/{client_order_id}")
    async def cancel_open_order_endpoint(client_order_id: str) -> dict[str, Any]:
        try:
            return await engine.cancel_open_order(client_order_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/alerts")
    async def list_price_alerts(active_only: bool = Query(default=False)) -> dict[str, Any]:
        return {"alerts": db.get_price_alerts(active_only=active_only, limit=100)}

    @app.post("/api/alerts")
    async def create_price_alert_endpoint(req: PriceAlertRequest) -> dict[str, Any]:
        sym = _normalize_symbol(req.symbol)
        alert = db.create_price_alert(
            symbol=sym,
            condition=req.condition,
            target_price=req.target_price,
            note=req.note,
        )
        await ws_manager.broadcast({"type": "price_alert_created", "data": alert})
        return {"alert": alert, "alerts": db.get_price_alerts(active_only=False, limit=60)}

    @app.delete("/api/alerts/{alert_id}")
    async def delete_price_alert_endpoint(alert_id: int) -> dict[str, Any]:
        removed = db.delete_price_alert(alert_id)
        if not removed:
            raise HTTPException(status_code=404, detail="Price alert tidak ditemukan.")
        return {"deleted": True, "id": alert_id, "alerts": db.get_price_alerts(active_only=False, limit=60)}

    @app.get("/api/trades")
    async def list_trades(limit: int = Query(default=100, ge=1, le=500)) -> dict[str, Any]:
        return {"trades": db.get_trades(limit=limit)}

    @app.get("/api/equity")
    async def get_equity_history(limit: int = Query(default=500, ge=10, le=2000)) -> dict[str, Any]:
        return {"snapshots": db.get_equity_snapshots(limit=limit)}

    @app.get("/api/ai-logs")
    async def list_ai_logs(
        limit: int = Query(default=50, ge=1, le=200),
        symbol: str | None = Query(default=None),
    ) -> dict[str, Any]:
        sym = _normalize_symbol(symbol) if symbol else None
        return {"logs": db.get_ai_logs(limit=limit, symbol=sym)}

    @app.get("/api/news")
    async def get_news(
        symbol: str | None = Query(default=None),
        limit: int = Query(default=10, ge=1, le=30),
    ) -> dict[str, Any]:
        sym = _normalize_symbol(symbol) if symbol else None
        items = await asyncio.to_thread(news_feed.as_dicts, sym, limit)
        return {"items": items}

    @app.get("/api/models")
    async def list_models() -> dict[str, Any]:
        models = await asyncio.to_thread(model_manager.list_saved_models)
        return {"models": models}

    @app.get("/api/ml/drift")
    async def get_drift_status() -> dict[str, Any]:
        return await asyncio.to_thread(engine.get_drift_overview)

    @app.post("/api/ml/retrain-all")
    async def retrain_all_models() -> dict[str, Any]:
        results: list[dict[str, Any]] = []
        for sym in cfg.watchlist_symbols:
            res = await asyncio.to_thread(engine.retrain_symbol_sync, sym, cfg.timeframe, cfg.history_bars, "MANUAL_BATCH")
            results.append(res)
        return {"retrained": results, "drift": await asyncio.to_thread(engine.get_drift_overview)}

    @app.post("/api/bot/start")
    async def start_bot() -> dict[str, Any]:
        summary = await engine.start()
        return {"status": "running", "summary": summary}

    @app.post("/api/bot/pause")
    async def pause_bot() -> dict[str, Any]:
        summary = await engine.pause()
        return {"status": "paused", "summary": summary}

    @app.post("/api/bot/cycle-now")
    async def run_cycle_now(req: CycleRequest | None = None) -> dict[str, Any]:
        payload = req or CycleRequest()
        symbols = [_normalize_symbol(s) for s in payload.symbols] if payload.symbols else None
        return await engine.run_cycle(symbols=symbols, log_neutral=True, force_ai=payload.force_ai)

    @app.post("/api/bot/kill-switch")
    async def toggle_kill_switch(req: KillSwitchRequest) -> dict[str, Any]:
        db.update_account_state(kill_switch=req.enabled)
        if req.enabled:
            await engine.pause()
            await asyncio.to_thread(
                notifier.notify_risk_or_drift,
                "EMERGENCY KILL-SWITCH AKTIF",
                "Seluruh entry baru dihentikan dan loop otomatis telah dijeda.",
                "danger",
                None,
            )
        summary = await asyncio.to_thread(engine.get_portfolio_summary, False)
        await ws_manager.broadcast({"type": "kill_switch", "data": summary})
        return {"kill_switch": req.enabled, "summary": summary}

    @app.post("/api/bot/reset")
    async def reset_paper_account(req: ResetAccountRequest) -> dict[str, Any]:
        await engine.pause()
        async with engine._cycle_lock:
            db.reset_account(initial_capital=req.initial_capital)
            engine.latest_scans.clear()
            engine.funnel_tracker.reset()
            summary = await asyncio.to_thread(engine.get_portfolio_summary, False)
        await ws_manager.broadcast({"type": "account_reset", "data": summary})
        return {"status": "reset", "summary": summary}

    @app.post("/api/ai/analyze")
    async def analyze_now(req: AnalyzeRequest) -> dict[str, Any]:
        sym = _normalize_symbol(req.symbol)
        await ws_manager.broadcast(
            {
                "type": "bot_activity",
                "data": {
                    "stage": "AI_VALIDATING",
                    "symbol": sym,
                    "message": f"Gemini AI memvalidasi risiko & sentimen {sym}...",
                },
            }
        )
        try:
            result = await asyncio.to_thread(engine.analyze_symbol_sync, sym)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        await ws_manager.broadcast({"type": "ai_analysis", "data": result})
        return result

    @app.post("/api/ml/train")
    async def train_model(req: TrainRequest) -> dict[str, Any]:
        sym = _normalize_symbol(req.symbol)
        try:
            return await asyncio.to_thread(
                engine.retrain_symbol_sync, sym, req.timeframe, req.bars, "MANUAL"
            )
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/backtest/run")
    async def run_backtest(req: BacktestRequest) -> dict[str, Any]:
        sym = _normalize_symbol(req.symbol)
        allow_short = (
            (cfg.market_type == "futures" and cfg.enable_short_selling)
            if req.allow_short is None
            else bool(req.allow_short)
        )
        bt_market_type = "futures" if allow_short else cfg.market_type
        bt_leverage = cfg.futures_leverage if (allow_short or bt_market_type == "futures") else 1
        r_params = RiskParams(
            risk_per_trade_pct=req.risk_per_trade_pct or cfg.risk_per_trade_pct,
            max_position_pct=req.max_position_pct or cfg.max_position_pct,
            max_open_positions=cfg.max_open_positions,
            atr_sl_mult=req.atr_sl_mult or cfg.atr_sl_mult,
            atr_tp_mult=req.atr_tp_mult or cfg.atr_tp_mult,
            enable_partial_tp=(
                cfg.enable_partial_tp if req.enable_partial_tp is None else req.enable_partial_tp
            ),
            partial_tp_ratio=req.partial_tp_ratio or cfg.partial_tp_ratio,
            atr_tp1_mult=req.atr_tp1_mult or cfg.atr_tp1_mult,
            move_sl_to_breakeven_on_tp1=cfg.move_sl_to_breakeven_on_tp1,
            trailing_stop_enabled=cfg.trailing_stop_enabled,
            trailing_stop_atr_mult=cfg.trailing_stop_atr_mult,
            max_daily_loss_pct=cfg.max_daily_loss_pct,
            max_total_drawdown_pct=cfg.max_total_drawdown_pct,
            fee_rate=cfg.fee_rate,
            slippage_rate=cfg.slippage_rate,
            market_type=bt_market_type,
            enable_short_selling=allow_short,
            leverage=bt_leverage,
            min_ev_edge_pct=cfg.min_ev_edge_pct,
            kelly_fraction=cfg.kelly_fraction,
        )
        use_ev_gate = cfg.enable_ev_gate if req.enable_ev_gate is None else bool(req.enable_ev_gate)
        use_kelly = cfg.enable_kelly_sizing if req.enable_kelly_sizing is None else bool(req.enable_kelly_sizing)
        use_crew = cfg.enable_strategy_crew if req.enable_strategy_crew is None else bool(req.enable_strategy_crew)
        use_bayes = cfg.enable_bayesian_fusion if req.enable_bayesian_fusion is None else bool(req.enable_bayesian_fusion)
        use_deriv = (
            cfg.enable_derivatives_features if req.enable_derivatives is None else req.enable_derivatives
        )
        use_xgb = cfg.enable_ensemble_xgb if req.enable_ensemble_xgb is None else req.enable_ensemble_xgb
        use_regime = (
            cfg.enable_regime_switching
            if req.enable_regime_switching is None
            else req.enable_regime_switching
        )
        bt_model_mgr = SignalModelManager(
            models_dir=cfg.models_dir,
            horizon_bars=cfg.horizon_bars,
            target_return_pct=cfg.target_return_pct,
            buy_prob_threshold=req.buy_prob_threshold or cfg.buy_prob_threshold,
            sell_prob_threshold=req.sell_prob_threshold or cfg.sell_prob_threshold,
            enable_ensemble_xgb=use_xgb,
            lgbm_weight=cfg.lgbm_weight,
            enable_regime_switching=use_regime,
            labeling_mode=cfg.labeling_mode,
            enable_alpha_features=cfg.enable_alpha_features,
            enable_prob_calibration=cfg.enable_prob_calibration,
            tp_atr_mult=r_params.atr_tp_mult,
            sl_atr_mult=r_params.atr_sl_mult,
        )
        try:
            raw_df = await asyncio.to_thread(market_data.fetch_ohlcv, sym, req.timeframe, req.bars, True, False)
            enriched = await asyncio.to_thread(
                derivatives_service.enrich_ohlcv, raw_df, sym, req.timeframe, use_deriv
            )
            if cfg.enable_alpha_features and resolve_instrument(sym).asset_class == "crypto" and sym != "BTC/USDT":
                try:
                    btc_raw = await asyncio.to_thread(
                        market_data.fetch_ohlcv, "BTC/USDT", req.timeframe, req.bars, True, False
                    )
                    enriched = merge_btc_context_causal(enriched, btc_raw)
                except Exception:  # noqa: BLE001
                    pass
            fx_rate = await asyncio.to_thread(market_data.get_quote_to_usd, sym)
            report = await asyncio.to_thread(
                run_walk_forward_backtest,
                bt_model_mgr,
                sym,
                req.timeframe,
                enriched,
                req.initial_capital,
                req.buy_prob_threshold,
                req.sell_prob_threshold,
                r_params,
                5,
                False,
                use_regime,
                allow_short,
                use_ev_gate,
                use_kelly,
                use_crew,
                use_bayes,
                fx_rate,
            )
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return report.to_dict()

    @app.post("/api/quant/portfolio-backtest")
    async def run_quant_portfolio_backtest(req: PortfolioBacktestRequest) -> dict[str, Any]:
        symbols = [_normalize_symbol(s) for s in req.symbols if s.strip()]
        if not symbols:
            raise HTTPException(status_code=400, detail="Minimal 1 simbol diperlukan.")
        use_deriv = (
            cfg.enable_derivatives_features if req.enable_derivatives is None else req.enable_derivatives
        )
        use_xgb = cfg.enable_ensemble_xgb if req.enable_ensemble_xgb is None else req.enable_ensemble_xgb
        use_regime = (
            cfg.enable_regime_switching
            if req.enable_regime_switching is None
            else req.enable_regime_switching
        )
        r_params = RiskParams(
            risk_per_trade_pct=req.risk_per_trade_pct or cfg.risk_per_trade_pct,
            max_position_pct=req.max_position_pct or cfg.max_position_pct,
            max_open_positions=req.max_open_positions,
            atr_sl_mult=req.atr_sl_mult or cfg.atr_sl_mult,
            atr_tp_mult=req.atr_tp_mult or cfg.atr_tp_mult,
            enable_partial_tp=(
                cfg.enable_partial_tp if req.enable_partial_tp is None else req.enable_partial_tp
            ),
            partial_tp_ratio=cfg.partial_tp_ratio,
            atr_tp1_mult=cfg.atr_tp1_mult,
            move_sl_to_breakeven_on_tp1=cfg.move_sl_to_breakeven_on_tp1,
            trailing_stop_enabled=cfg.trailing_stop_enabled,
            trailing_stop_atr_mult=cfg.trailing_stop_atr_mult,
            max_daily_loss_pct=cfg.max_daily_loss_pct,
            max_total_drawdown_pct=cfg.max_total_drawdown_pct,
            fee_rate=cfg.fee_rate,
            slippage_rate=cfg.slippage_rate,
            min_ev_edge_pct=cfg.min_ev_edge_pct,
            kelly_fraction=cfg.kelly_fraction,
        )
        use_ev_gate = cfg.enable_ev_gate if req.enable_ev_gate is None else bool(req.enable_ev_gate)
        use_kelly = cfg.enable_kelly_sizing if req.enable_kelly_sizing is None else bool(req.enable_kelly_sizing)
        use_crew = cfg.enable_strategy_crew if req.enable_strategy_crew is None else bool(req.enable_strategy_crew)
        use_bayes = cfg.enable_bayesian_fusion if req.enable_bayesian_fusion is None else bool(req.enable_bayesian_fusion)
        bt_mgr = SignalModelManager(
            models_dir=cfg.models_dir,
            horizon_bars=cfg.horizon_bars,
            target_return_pct=cfg.target_return_pct,
            buy_prob_threshold=req.buy_prob_threshold or cfg.buy_prob_threshold,
            sell_prob_threshold=req.sell_prob_threshold or cfg.sell_prob_threshold,
            enable_ensemble_xgb=use_xgb,
            lgbm_weight=cfg.lgbm_weight,
            enable_regime_switching=use_regime,
            labeling_mode=cfg.labeling_mode,
            enable_alpha_features=cfg.enable_alpha_features,
            enable_prob_calibration=cfg.enable_prob_calibration,
            tp_atr_mult=r_params.atr_tp_mult,
            sl_atr_mult=r_params.atr_sl_mult,
        )

        def _exec_portfolio() -> dict[str, Any]:
            sym_dfs = {}
            fx_rates = {}
            for sym in symbols:
                raw_df = market_data.fetch_ohlcv(sym, req.timeframe, req.bars, True, False)
                sym_dfs[sym] = derivatives_service.enrich_ohlcv(raw_df, sym, req.timeframe, use_deriv)
                fx_rates[sym] = market_data.get_quote_to_usd(sym)
            return run_portfolio_backtest(
                model_manager=bt_mgr,
                symbol_dfs=sym_dfs,
                timeframe=req.timeframe,
                initial_capital=req.initial_capital,
                buy_prob_threshold=req.buy_prob_threshold,
                sell_prob_threshold=req.sell_prob_threshold,
                risk_params=r_params,
                n_splits=5,
                enable_regime_switching=use_regime,
                enable_ev_gate=use_ev_gate,
                enable_kelly_sizing=use_kelly,
                enable_strategy_crew=use_crew,
                enable_bayesian_fusion=use_bayes,
                fx_rates_by_symbol=fx_rates,
            )

        try:
            return await asyncio.to_thread(_exec_portfolio)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/quant/optimize")
    async def run_quant_optimizer(req: OptimizerRequest) -> dict[str, Any]:
        sym = _normalize_symbol(req.symbol)
        use_deriv = (
            cfg.enable_derivatives_features if req.enable_derivatives is None else req.enable_derivatives
        )
        use_xgb = cfg.enable_ensemble_xgb if req.enable_ensemble_xgb is None else req.enable_ensemble_xgb
        use_regime = (
            cfg.enable_regime_switching
            if req.enable_regime_switching is None
            else req.enable_regime_switching
        )
        opt_mgr = SignalModelManager(
            models_dir=cfg.models_dir,
            horizon_bars=cfg.horizon_bars,
            target_return_pct=cfg.target_return_pct,
            buy_prob_threshold=cfg.buy_prob_threshold,
            sell_prob_threshold=cfg.sell_prob_threshold,
            enable_ensemble_xgb=use_xgb,
            lgbm_weight=cfg.lgbm_weight,
            enable_regime_switching=use_regime,
            labeling_mode=cfg.labeling_mode,
            enable_alpha_features=cfg.enable_alpha_features,
            enable_prob_calibration=cfg.enable_prob_calibration,
            tp_atr_mult=cfg.atr_tp_mult,
            sl_atr_mult=cfg.atr_sl_mult,
        )
        base_rp = RiskParams(
            risk_per_trade_pct=cfg.risk_per_trade_pct,
            max_position_pct=cfg.max_position_pct,
            max_open_positions=cfg.max_open_positions,
            atr_sl_mult=cfg.atr_sl_mult,
            atr_tp_mult=cfg.atr_tp_mult,
            enable_partial_tp=cfg.enable_partial_tp,
            partial_tp_ratio=cfg.partial_tp_ratio,
            atr_tp1_mult=cfg.atr_tp1_mult,
            move_sl_to_breakeven_on_tp1=cfg.move_sl_to_breakeven_on_tp1,
            trailing_stop_enabled=cfg.trailing_stop_enabled,
            trailing_stop_atr_mult=cfg.trailing_stop_atr_mult,
            max_daily_loss_pct=cfg.max_daily_loss_pct,
            max_total_drawdown_pct=cfg.max_total_drawdown_pct,
            fee_rate=cfg.fee_rate,
            slippage_rate=cfg.slippage_rate,
            market_type=cfg.market_type,
            enable_short_selling=bool(cfg.market_type == "futures" and cfg.enable_short_selling),
            leverage=cfg.futures_leverage if cfg.market_type == "futures" else 1,
            min_ev_edge_pct=cfg.min_ev_edge_pct,
            kelly_fraction=cfg.kelly_fraction,
        )
        use_ev_gate = cfg.enable_ev_gate if req.enable_ev_gate is None else bool(req.enable_ev_gate)
        use_kelly = cfg.enable_kelly_sizing if req.enable_kelly_sizing is None else bool(req.enable_kelly_sizing)
        use_crew = cfg.enable_strategy_crew if req.enable_strategy_crew is None else bool(req.enable_strategy_crew)
        use_bayes = cfg.enable_bayesian_fusion if req.enable_bayesian_fusion is None else bool(req.enable_bayesian_fusion)
        try:
            raw_df = await asyncio.to_thread(market_data.fetch_ohlcv, sym, req.timeframe, req.bars, True, False)
            enriched = await asyncio.to_thread(
                derivatives_service.enrich_ohlcv, raw_df, sym, req.timeframe, use_deriv
            )
            if cfg.enable_alpha_features and resolve_instrument(sym).asset_class == "crypto" and sym != "BTC/USDT":
                try:
                    btc_raw = await asyncio.to_thread(
                        market_data.fetch_ohlcv, "BTC/USDT", req.timeframe, req.bars, True, False
                    )
                    enriched = merge_btc_context_causal(enriched, btc_raw)
                except Exception:  # noqa: BLE001
                    pass
            fx_rate = await asyncio.to_thread(market_data.get_quote_to_usd, sym)
            return await asyncio.to_thread(
                run_walk_forward_optimizer,
                opt_mgr,
                sym,
                req.timeframe,
                enriched,
                req.initial_capital,
                base_rp,
                use_regime,
                5,
                use_ev_gate,
                use_kelly,
                use_crew,
                use_bayes,
                fx_rate,
            )
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/analytics/overview")
    async def get_analytics_overview() -> dict[str, Any]:
        def _compute() -> dict[str, Any]:
            veto = compute_ai_veto_scorecard(
                db=db,
                market_data=market_data,
                timeframe=cfg.timeframe,
                horizon_bars=cfg.horizon_bars,
            )
            trade_stats = compute_trade_analytics(db)
            return {"veto_scorecard": veto, "trade_analytics": trade_stats}

        return await asyncio.to_thread(_compute)

    @app.get("/api/export/trades.csv")
    async def download_trades_csv() -> Response:
        csv_text = await asyncio.to_thread(export_trades_csv, db.get_trades(limit=500))
        return Response(
            content=csv_text,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="octaviq_trades.csv"'},
        )

    @app.get("/api/export/ai-logs.csv")
    async def download_ai_logs_csv() -> Response:
        csv_text = await asyncio.to_thread(export_ai_logs_csv, db.get_ai_logs(limit=500))
        return Response(
            content=csv_text,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="octaviq_ai_logs.csv"'},
        )

    @app.get("/api/export/equity.csv")
    async def download_equity_csv() -> Response:
        csv_text = await asyncio.to_thread(export_equity_csv, db.get_equity_snapshots(limit=2000))
        return Response(
            content=csv_text,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="octaviq_equity.csv"'},
        )

    @app.get("/api/export/journal.md")
    async def download_journal_md() -> Response:
        def _build_md() -> str:
            summary = engine.get_portfolio_summary(refresh_prices=False)
            trade_stats = compute_trade_analytics(db)
            veto = compute_ai_veto_scorecard(
                db=db, market_data=market_data, timeframe=cfg.timeframe, horizon_bars=cfg.horizon_bars
            )
            drift = engine.get_drift_overview()
            trades = db.get_trades(limit=500)
            logs = db.get_ai_logs(limit=500)
            return export_weekly_journal_markdown(summary, trade_stats, veto, drift, trades, logs)

        md_text = await asyncio.to_thread(_build_md)
        return Response(
            content=md_text,
            media_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="octaviq_trading_journal.md"'},
        )

    @app.post("/api/notifications/test")
    async def test_notifications() -> dict[str, Any]:
        return await asyncio.to_thread(notifier.send_test_alert)

    @app.post("/api/notifications/daily-summary")
    async def send_daily_summary_now() -> dict[str, Any]:
        summary = await asyncio.to_thread(engine.get_portfolio_summary, False)
        res = await asyncio.to_thread(notifier.notify_daily_report, summary, True)
        return res or {"telegram": {"sent": False, "detail": "not_configured"}, "discord": {"sent": False, "detail": "not_configured"}}

    @app.get("/api/broker/testnet/status")
    async def check_testnet_status() -> dict[str, Any]:
        return await asyncio.to_thread(broker.test_testnet_connection)

    @app.post("/api/broker/sync-capital")
    async def sync_exchange_capital() -> dict[str, Any]:
        try:
            async with engine._cycle_lock:
                res = await asyncio.to_thread(engine.sync_capital_from_exchange_sync)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        await ws_manager.broadcast({"type": "summary", "data": res["summary"]})
        return res

    @app.post("/api/broker/reconcile")
    async def reconcile_exchange_now() -> dict[str, Any]:
        report = await asyncio.to_thread(engine.reconcile_exchange_sync)
        await ws_manager.broadcast({"type": "reconciliation", "data": report})
        return report

    @app.get("/api/ops/health")
    async def get_ops_health() -> dict[str, Any]:
        return await asyncio.to_thread(engine.get_ops_health)

    @app.get("/api/ops/readiness")
    async def get_ops_readiness() -> dict[str, Any]:
        return await asyncio.to_thread(engine.get_live_readiness_report)

    @app.get("/api/scanner/latest")
    async def get_latest_scanner() -> dict[str, Any]:
        return engine.last_scanner_result or {
            "candidates": [],
            "recommended_watchlist": cfg.watchlist_symbols,
            "applied_watchlist": cfg.watchlist_symbols,
        }

    @app.post("/api/scanner/run")
    async def run_market_scanner(req: ScannerRunRequest | None = None) -> dict[str, Any]:
        payload = req or ScannerRunRequest()
        try:
            res = await asyncio.to_thread(
                engine.run_scanner_sync,
                payload.top_n,
                payload.min_volume_usd,
                payload.apply_watchlist,
                None,
            )
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        if payload.apply_watchlist:
            await ws_manager.broadcast({"type": "scanner_updated", "data": res})
        return res

    @app.post("/api/ops/backup")
    async def trigger_db_backup() -> dict[str, Any]:
        try:
            return await asyncio.to_thread(engine.run_backup_sync)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @app.get("/api/ai/providers")
    async def get_ai_providers_status() -> dict[str, Any]:
        return gemini_validator.get_providers_status()

    @app.post("/api/ai/probe")
    async def probe_ai_providers() -> dict[str, Any]:
        return await asyncio.to_thread(gemini_validator.probe_configured_providers)

    @app.get("/api/settings")
    async def get_settings() -> dict[str, Any]:
        pub = cfg.to_public_dict()
        pub["ai_providers_status"] = gemini_validator.get_providers_status()
        return pub

    @app.put("/api/settings")
    async def update_settings(req: SettingsUpdateRequest) -> dict[str, Any]:
        updates = req.model_dump(exclude_none=True)
        to_persist_db: dict[str, Any] = {}

        if updates.get("execution_mode") == "EXCHANGE_LIVE" and not cfg.live_trading_armed:
            raise HTTPException(
                status_code=400,
                detail="Mode EXCHANGE_LIVE terkunci. Atur LIVE_TRADING_ARMED=true di .env lalu restart server.",
            )

        target_ex = str(updates.get("testnet_exchange") or cfg.testnet_exchange).strip().lower()
        target_mt = str(updates.get("market_type") or cfg.market_type).strip().lower()
        for field_name, env_key in SECRET_ENV_FIELDS.items():
            if field_name in updates:
                raw_val = str(updates.pop(field_name)).strip()
                if field_name == "testnet_api_key":
                    if target_ex == "bybit":
                        ex_attr, ex_env = "bybit_testnet_api_key", "BYBIT_TESTNET_API_KEY"
                    elif target_mt == "futures":
                        ex_attr, ex_env = "binance_futures_testnet_api_key", "BINANCE_FUTURES_TESTNET_API_KEY"
                    else:
                        ex_attr, ex_env = "binance_testnet_api_key", "BINANCE_TESTNET_API_KEY"
                    setattr(cfg, ex_attr, raw_val)
                    if not offline_mode:
                        persist_env_value(ex_env, raw_val)
                elif field_name == "testnet_api_secret":
                    if target_ex == "bybit":
                        ex_attr, ex_env = "bybit_testnet_api_secret", "BYBIT_TESTNET_API_SECRET"
                    elif target_mt == "futures":
                        ex_attr, ex_env = "binance_futures_testnet_api_secret", "BINANCE_FUTURES_TESTNET_API_SECRET"
                    else:
                        ex_attr, ex_env = "binance_testnet_api_secret", "BINANCE_TESTNET_API_SECRET"
                    setattr(cfg, ex_attr, raw_val)
                    if not offline_mode:
                        persist_env_value(ex_env, raw_val)
                else:
                    setattr(cfg, field_name, raw_val)
                    if not offline_mode:
                        persist_env_value(env_key, raw_val)

        if "telegram_chat_id" in updates and not offline_mode:
            persist_env_value("TELEGRAM_CHAT_ID", str(updates["telegram_chat_id"]).strip())

        if "gemini_model" in updates:
            model = str(updates["gemini_model"]).strip()
            if any(model.startswith(p) for p in DEPRECATED_MODEL_PREFIXES):
                model = "gemini-4-hydrogen"
            updates["gemini_model"] = model

        if "ai_provider_order" in updates:
            raw_ord = updates.pop("ai_provider_order")
            items = raw_ord if isinstance(raw_ord, list) else str(raw_ord or "").split(",")
            clean_ord = ",".join(str(x).strip().lower() for x in items if str(x).strip())
            if clean_ord:
                cfg.ai_provider_order = clean_ord
                to_persist_db["ai_provider_order"] = ",".join(cfg.ai_provider_order_list)
                if not offline_mode:
                    persist_env_value("AI_PROVIDER_ORDER", ",".join(cfg.ai_provider_order_list))

        if "watchlist" in updates:
            clean_list = [_normalize_symbol(s) for s in updates["watchlist"] if s.strip()]
            if clean_list:
                cfg.watchlist = ",".join(clean_list)
                to_persist_db["watchlist"] = clean_list
            updates.pop("watchlist")

        for key, value in updates.items():
            if key in ENV_ONLY_LOCKED_FIELDS:
                continue
            if hasattr(cfg, key):
                setattr(cfg, key, value)
                to_persist_db[key] = value

        if to_persist_db:
            db.set_runtime_settings(to_persist_db)

        try:
            engine.sync_components_from_config()
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        public_cfg = cfg.to_public_dict()
        public_cfg["ai_providers_status"] = gemini_validator.get_providers_status()
        await ws_manager.broadcast({"type": "settings_updated", "data": public_cfg})
        return public_cfg

    @app.websocket("/ws/live")
    async def ws_live(websocket: WebSocket) -> None:
        if auth_manager.is_enforced:
            token = auth_manager.extract_token_from_headers_and_cookies(
                websocket.headers, websocket.cookies, websocket.query_params, allow_query_token=True
            )
            if auth_manager.verify_token(token) is None:
                await websocket.close(code=4401, reason="Unauthorized")
                return

        await ws_manager.connect(websocket)
        try:
            summary = await asyncio.to_thread(engine.get_portfolio_summary, False)
            await websocket.send_json({"type": "init", "data": summary})
            while True:
                msg = await websocket.receive_text()
                if msg == "ping":
                    await websocket.send_json({"type": "pong"})
                elif msg.startswith("{"):
                    try:
                        import json as _json
                        cmd = _json.loads(msg)
                        if isinstance(cmd, dict) and cmd.get("type") == "focus_symbol" and cmd.get("symbol"):
                            engine.ws_stream.set_focus_symbol(_normalize_symbol(str(cmd["symbol"])))
                    except Exception:  # noqa: BLE001
                        pass
        except WebSocketDisconnect:
            ws_manager.disconnect(websocket)
        except Exception:  # noqa: BLE001
            ws_manager.disconnect(websocket)

    return app


app = create_app()
