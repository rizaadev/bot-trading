"""Pydantic request/response schemas for the FastAPI trading dashboard API (v4 Production)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=256)


class PasswordChangeRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=6, max_length=256)


class BacktestRequest(BaseModel):
    symbol: str = Field(default="BTC/USDT")
    timeframe: str = Field(default="1h")
    bars: int = Field(default=800, ge=240, le=3000)
    initial_capital: float = Field(default=10000.0, gt=100.0)
    buy_prob_threshold: float | None = Field(default=None, ge=0.50, le=0.90)
    sell_prob_threshold: float | None = Field(default=None, ge=0.10, le=0.50)
    risk_per_trade_pct: float | None = Field(default=None, gt=0.001, le=0.10)
    max_position_pct: float | None = Field(default=None, gt=0.02, le=0.95)
    atr_sl_mult: float | None = Field(default=None, ge=0.5, le=10.0)
    atr_tp_mult: float | None = Field(default=None, ge=0.5, le=15.0)
    enable_derivatives: bool | None = None
    enable_ensemble_xgb: bool | None = None
    enable_regime_switching: bool | None = None
    enable_partial_tp: bool | None = None
    partial_tp_ratio: float | None = Field(default=None, ge=0.10, le=0.80)
    atr_tp1_mult: float | None = Field(default=None, ge=0.5, le=8.0)
    allow_short: bool | None = None
    enable_ev_gate: bool | None = None
    enable_kelly_sizing: bool | None = None
    enable_strategy_crew: bool | None = None
    enable_bayesian_fusion: bool | None = None


class PortfolioBacktestRequest(BaseModel):
    symbols: list[str] = Field(default_factory=lambda: ["BTC/USDT", "ETH/USDT", "SOL/USDT"])
    timeframe: str = Field(default="1h")
    bars: int = Field(default=700, ge=240, le=3000)
    initial_capital: float = Field(default=10000.0, gt=100.0)
    max_open_positions: int = Field(default=3, ge=1, le=10)
    buy_prob_threshold: float | None = Field(default=None, ge=0.50, le=0.90)
    sell_prob_threshold: float | None = Field(default=None, ge=0.10, le=0.50)
    risk_per_trade_pct: float | None = Field(default=None, gt=0.001, le=0.10)
    max_position_pct: float | None = Field(default=None, gt=0.02, le=0.95)
    atr_sl_mult: float | None = Field(default=None, ge=0.5, le=10.0)
    atr_tp_mult: float | None = Field(default=None, ge=0.5, le=15.0)
    enable_derivatives: bool | None = None
    enable_ensemble_xgb: bool | None = None
    enable_regime_switching: bool | None = None
    enable_partial_tp: bool | None = None
    enable_ev_gate: bool | None = None
    enable_kelly_sizing: bool | None = None
    enable_strategy_crew: bool | None = None
    enable_bayesian_fusion: bool | None = None


class OptimizerRequest(BaseModel):
    symbol: str = Field(default="BTC/USDT")
    timeframe: str = Field(default="1h")
    bars: int = Field(default=800, ge=280, le=3000)
    initial_capital: float = Field(default=10000.0, gt=100.0)
    enable_derivatives: bool | None = None
    enable_ensemble_xgb: bool | None = None
    enable_regime_switching: bool | None = None
    enable_ev_gate: bool | None = None
    enable_kelly_sizing: bool | None = None
    enable_strategy_crew: bool | None = None
    enable_bayesian_fusion: bool | None = None


class TrainRequest(BaseModel):
    symbol: str = Field(default="BTC/USDT")
    timeframe: str = Field(default="1h")
    bars: int = Field(default=1000, ge=240, le=3000)


class AnalyzeRequest(BaseModel):
    symbol: str = Field(default="BTC/USDT")


class ManualEntryRequest(BaseModel):
    symbol: str = Field(default="BTC/USDT")
    side: Literal["LONG", "SHORT"] = Field(default="LONG")
    size_multiplier: float = Field(default=1.0, gt=0.05, le=1.0)
    dry_run: bool = Field(default=False)
    note: str = Field(default="", max_length=200)
    order_mode: Literal["AUTO", "MARKET", "LIMIT", "LIMIT_GTC"] = Field(default="AUTO")
    limit_price: float | None = Field(default=None, gt=0.0)


class ModifyPositionRequest(BaseModel):
    stop_loss: float | None = Field(default=None, gt=0.0)
    take_profit: float | None = Field(default=None, gt=0.0)
    move_to_breakeven: bool = Field(default=False)


class PriceAlertRequest(BaseModel):
    symbol: str = Field(default="BTC/USDT")
    condition: Literal["ABOVE", "BELOW"] = Field(default="ABOVE")
    target_price: float = Field(gt=0.0)
    note: str = Field(default="", max_length=160)


class ManualCloseRequest(BaseModel):
    close_ratio: float = Field(default=1.0, ge=0.05, le=1.0)


class KillSwitchRequest(BaseModel):
    enabled: bool


class ResetAccountRequest(BaseModel):
    initial_capital: float = Field(default=10000.0, gt=100.0)


class CycleRequest(BaseModel):
    symbols: list[str] | None = None
    force_ai: bool = False


class ScannerRunRequest(BaseModel):
    top_n: int | None = Field(default=None, ge=1, le=12)
    min_volume_usd: float | None = Field(default=None, ge=1_000_000.0)
    apply_watchlist: bool = False


class SettingsUpdateRequest(BaseModel):
    gemini_api_key: str | None = None
    gemini_model: str | None = None
    enable_google_search: bool | None = None
    validation_cooldown_sec: int | None = Field(default=None, ge=30, le=86400)
    ai_routing_strategy: Literal["failover", "round_robin"] | None = None
    ai_provider_order: list[str] | str | None = None

    deepseek_api_key: str | None = None
    deepseek_model: str | None = None
    anthropic_api_key: str | None = None
    anthropic_model: str | None = None
    groq_api_key: str | None = None
    groq_model: str | None = None
    openrouter_api_key: str | None = None
    openrouter_model: str | None = None
    openai_api_key: str | None = None
    openai_model: str | None = None
    openai_base_url: str | None = None

    exchange_id: str | None = None
    watchlist: list[str] | None = None
    timeframe: Literal["1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h", "6h", "12h", "1d"] | None = None
    history_bars: int | None = Field(default=None, ge=300, le=10000)
    enable_derivatives_features: bool | None = None
    enable_ws_market_stream: bool | None = None
    enable_user_data_ws: bool | None = None

    labeling_mode: Literal["triple_barrier", "forward_return"] | None = None
    enable_alpha_features: bool | None = None
    enable_prob_calibration: bool | None = None
    enable_model_quality_gate: bool | None = None
    min_model_oos_auc: float | None = Field(default=None, ge=0.45, le=0.75)
    max_model_brier_score: float | None = Field(default=None, ge=0.10, le=0.50)

    market_type: Literal["spot", "futures"] | None = None
    enable_short_selling: bool | None = None
    futures_leverage: int | None = Field(default=None, ge=1, le=5)
    futures_margin_mode: Literal["isolated"] | None = None

    buy_prob_threshold: float | None = Field(default=None, ge=0.50, le=0.90)
    sell_prob_threshold: float | None = Field(default=None, ge=0.10, le=0.50)
    enable_ensemble_xgb: bool | None = None
    lgbm_weight: float | None = Field(default=None, ge=0.0, le=1.0)
    enable_regime_switching: bool | None = None

    auto_retrain_enabled: bool | None = None
    retrain_interval_days: int | None = Field(default=None, ge=1, le=90)
    drift_accuracy_drop_pct: float | None = Field(default=None, ge=0.02, le=0.40)

    execution_mode: Literal["PAPER_LOCAL", "EXCHANGE_TESTNET", "EXCHANGE_LIVE"] | None = None
    testnet_exchange: Literal["binance", "bybit"] | None = None
    testnet_api_key: str | None = None
    testnet_api_secret: str | None = None

    live_exchange: Literal["binance", "bybit"] | None = None
    live_api_key: str | None = None
    live_api_secret: str | None = None
    live_max_order_usd: float | None = Field(default=None, ge=10.0, le=100000.0)
    live_max_total_exposure_usd: float | None = Field(default=None, ge=10.0, le=500000.0)

    order_type: Literal["MARKET", "LIMIT_IOC", "SMART_MAKER"] | None = None
    enable_exchange_native_sl_tp: bool | None = None
    max_spread_pct: float | None = Field(default=None, ge=0.0005, le=0.05)

    enable_auto_scanner: bool | None = None
    scanner_top_n: int | None = Field(default=None, ge=1, le=10)
    scanner_min_volume_usd: float | None = Field(default=None, ge=1_000_000.0, le=5_000_000_000.0)
    scanner_refresh_minutes: int | None = Field(default=None, ge=5, le=1440)
    enable_correlation_guard: bool | None = None
    max_pair_correlation: float | None = Field(default=None, ge=0.40, le=0.98)
    max_portfolio_heat_pct: float | None = Field(default=None, ge=0.01, le=0.30)

    enable_bayesian_fusion: bool | None = None
    enable_ev_gate: bool | None = None
    min_ev_edge_pct: float | None = Field(default=None, ge=-0.01, le=0.05)
    enable_kelly_sizing: bool | None = None
    kelly_fraction: float | None = Field(default=None, ge=0.05, le=1.0)
    enable_microstructure_vetting: bool | None = None
    vetting_min_depth_usd: float | None = Field(default=None, ge=1_000.0, le=50_000_000.0)
    vetting_max_abs_funding: float | None = Field(default=None, ge=0.0002, le=0.02)
    whipsaw_sl_limit: int | None = Field(default=None, ge=1, le=10)
    whipsaw_cooldown_minutes: int | None = Field(default=None, ge=5, le=1440)
    enable_strategy_crew: bool | None = None
    enable_macro_calendar_guard: bool | None = None
    macro_blackout_minutes: int | None = Field(default=None, ge=5, le=180)

    telegram_bot_token: str | None = None
    telegram_chat_id: str | None = None
    enable_telegram_commands: bool | None = None
    discord_webhook_url: str | None = None
    notify_on_trade: bool | None = None
    notify_on_veto: bool | None = None
    notify_on_risk_alert: bool | None = None
    notify_daily_summary: bool | None = None

    risk_per_trade_pct: float | None = Field(default=None, gt=0.001, le=0.10)
    max_position_pct: float | None = Field(default=None, gt=0.02, le=0.95)
    max_open_positions: int | None = Field(default=None, ge=1, le=10)
    atr_sl_mult: float | None = Field(default=None, ge=0.5, le=10.0)
    atr_tp_mult: float | None = Field(default=None, ge=0.5, le=15.0)
    enable_partial_tp: bool | None = None
    partial_tp_ratio: float | None = Field(default=None, ge=0.10, le=0.80)
    atr_tp1_mult: float | None = Field(default=None, ge=0.5, le=8.0)
    move_sl_to_breakeven_on_tp1: bool | None = None
    max_daily_loss_pct: float | None = Field(default=None, gt=0.005, le=0.50)
    max_total_drawdown_pct: float | None = Field(default=None, gt=0.01, le=0.80)
    max_data_staleness_sec: int | None = Field(default=None, ge=30, le=3600)
    max_consecutive_losses: int | None = Field(default=None, ge=1, le=20)
    loss_cooldown_minutes: int | None = Field(default=None, ge=5, le=1440)
    auto_backup_enabled: bool | None = None
    backup_keep_count: int | None = Field(default=None, ge=1, le=60)
    poll_interval_seconds: int | None = Field(default=None, ge=10, le=3600)
