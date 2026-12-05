"""Application configuration and persistent .env helpers (Octaviq v7.3 Production)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Literal

from dotenv import load_dotenv
from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from bot.data.instruments import normalize_instrument_symbol

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ENV_PATH = PROJECT_ROOT / ".env"

SUPPORTED_GEMINI_MODELS = (
    "gemini-4-hydrogen",
    "gemini-4-argon",
    "gemini-4-neon",
    "gemini-4-carbon",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
)

SUPPORTED_AI_PROVIDERS = (
    "gemini",
    "groq",
    "openrouter",
    "deepseek",
    "anthropic",
    "openai",
)

DEPRECATED_MODEL_PREFIXES = ("gemini-2.5", "gemini-2.0", "gemini-1.5", "gemini-1.0")


def _mask_secret(raw: str) -> str:
    parts = [p.strip() for p in raw.split(",") if p.strip()]
    if not parts:
        return ""
    first = parts[0]
    masked = f"{first[:4]}...{first[-4:]}" if len(first) >= 10 else "***"
    return f"{masked} (+{len(parts) - 1})" if len(parts) > 1 else masked


class BotConfig(BaseSettings):
    """Typed bot configuration loaded from environment and .env."""

    model_config = SettingsConfigDict(
        env_file=str(DEFAULT_ENV_PATH),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Operator Authentication & API Security
    auth_enabled: bool = Field(default=True)
    auth_username: str = Field(default="Rijalumami")
    auth_password_hash: str = Field(default="")
    auth_secret_key: str = Field(default="")
    auth_session_ttl_hours: int = Field(default=168, ge=1, le=720)

    # Gemini AI & Multi-Provider Quota Failover Router
    gemini_api_key: str = Field(default="")
    gemini_model: str = Field(default="gemini-4-hydrogen")
    enable_google_search: bool = Field(default=True)
    validation_cooldown_sec: int = Field(default=900, ge=30, le=86400)
    ai_routing_strategy: Literal["failover", "round_robin"] = Field(default="failover")
    ai_provider_order: str = Field(default="gemini,groq,openrouter,deepseek,anthropic,openai")

    deepseek_api_key: str = Field(default="")
    deepseek_model: str = Field(default="deepseek-chat")
    anthropic_api_key: str = Field(default="")
    anthropic_model: str = Field(default="claude-3-5-haiku-latest")
    groq_api_key: str = Field(default="")
    groq_model: str = Field(default="llama-3.3-70b-versatile")
    openrouter_api_key: str = Field(default="")
    openrouter_model: str = Field(default="deepseek/deepseek-chat-v3-0324:free")
    openai_api_key: str = Field(default="")
    openai_model: str = Field(default="gpt-4o-mini")
    openai_base_url: str = Field(default="https://api.openai.com/v1")

    # Market Data, WebSocket Stream & Derivatives
    exchange_id: str = Field(default="binance")
    watchlist: str = Field(default="BTC/USDT,ETH/USDT,SOL/USDT")
    timeframe: str = Field(default="1h")
    history_bars: int = Field(default=3000, ge=300, le=10000)
    enable_derivatives_features: bool = Field(default=True)
    enable_ws_market_stream: bool = Field(default=True)
    enable_user_data_ws: bool = Field(default=True)

    # ML Signal Model, Labeling, Calibration & Regime Switching
    horizon_bars: int = Field(default=4, ge=1, le=48)
    target_return_pct: float = Field(default=0.006, ge=0.001, le=0.10)
    buy_prob_threshold: float = Field(default=0.56, ge=0.50, le=0.90)
    sell_prob_threshold: float = Field(default=0.42, ge=0.10, le=0.50)
    enable_ensemble_xgb: bool = Field(default=True)
    lgbm_weight: float = Field(default=0.55, ge=0.0, le=1.0)
    enable_regime_switching: bool = Field(default=True)
    labeling_mode: Literal["triple_barrier", "forward_return"] = Field(default="triple_barrier")
    enable_alpha_features: bool = Field(default=True)
    enable_prob_calibration: bool = Field(default=True)
    enable_model_quality_gate: bool = Field(default=True)
    min_model_oos_auc: float = Field(default=0.51, ge=0.45, le=0.75)
    max_model_brier_score: float = Field(default=0.26, ge=0.10, le=0.50)

    # Market Type & Perpetual Futures Controls
    market_type: Literal["spot", "futures"] = Field(default="spot")
    enable_short_selling: bool = Field(default=False)
    futures_leverage: int = Field(default=1, ge=1, le=5)
    futures_margin_mode: Literal["isolated"] = Field(default="isolated")

    # Auto-Retraining & Model Drift Monitor
    auto_retrain_enabled: bool = Field(default=True)
    retrain_interval_days: int = Field(default=7, ge=1, le=90)
    drift_accuracy_drop_pct: float = Field(default=0.08, ge=0.02, le=0.40)
    drift_min_evaluated_predictions: int = Field(default=12, ge=5, le=200)

    # Execution Modes: PAPER_LOCAL, EXCHANGE_TESTNET, and .env-armed EXCHANGE_LIVE
    execution_mode: Literal["PAPER_LOCAL", "EXCHANGE_TESTNET", "EXCHANGE_LIVE"] = Field(
        default="PAPER_LOCAL"
    )
    testnet_exchange: Literal["binance", "bybit"] = Field(default="binance")
    testnet_api_key: str = Field(default="")
    testnet_api_secret: str = Field(default="")
    binance_testnet_api_key: str = Field(default="")
    binance_testnet_api_secret: str = Field(default="")
    binance_futures_testnet_api_key: str = Field(default="")
    binance_futures_testnet_api_secret: str = Field(default="")
    bybit_testnet_api_key: str = Field(default="")
    bybit_testnet_api_secret: str = Field(default="")

    # Hard-Guarded Live Trading Controls (LIVE_TRADING_ARMED must be set explicitly in .env)
    live_trading_armed: bool = Field(default=False)
    live_exchange: Literal["binance", "bybit"] = Field(default="binance")
    live_api_key: str = Field(default="")
    live_api_secret: str = Field(default="")
    live_max_order_usd: float = Field(default=100.0, ge=10.0, le=100000.0)
    live_max_total_exposure_usd: float = Field(default=500.0, ge=10.0, le=500000.0)

    # Production Execution Controls
    order_type: Literal["MARKET", "LIMIT_IOC", "SMART_MAKER"] = Field(default="MARKET")
    enable_exchange_native_sl_tp: bool = Field(default=True)
    max_spread_pct: float = Field(default=0.0035, ge=0.0005, le=0.05)

    # Dynamic Pair Scanner & Portfolio Correlation Guard (v6.0)
    enable_auto_scanner: bool = Field(default=False)
    scanner_top_n: int = Field(default=4, ge=1, le=10)
    scanner_min_volume_usd: float = Field(default=25_000_000.0, ge=1_000_000.0, le=5_000_000_000.0)
    scanner_refresh_minutes: int = Field(default=60, ge=5, le=1440)
    enable_correlation_guard: bool = Field(default=True)
    max_pair_correlation: float = Field(default=0.85, ge=0.40, le=0.98)
    max_portfolio_heat_pct: float = Field(default=0.06, ge=0.01, le=0.30)

    # Quant Intelligence v7.3 (Bayesian Fusion, EV_net Gate, Kelly Sizing, Vetting, Strategy Crew)
    enable_bayesian_fusion: bool = Field(default=True)
    enable_ev_gate: bool = Field(default=True)
    min_ev_edge_pct: float = Field(default=0.0005, ge=-0.01, le=0.05)
    enable_kelly_sizing: bool = Field(default=False)
    kelly_fraction: float = Field(default=0.25, ge=0.05, le=1.0)
    enable_microstructure_vetting: bool = Field(default=True)
    vetting_min_depth_usd: float = Field(default=25_000.0, ge=1_000.0, le=50_000_000.0)
    vetting_max_abs_funding: float = Field(default=0.0015, ge=0.0002, le=0.02)
    whipsaw_sl_limit: int = Field(default=2, ge=1, le=10)
    whipsaw_cooldown_minutes: int = Field(default=90, ge=5, le=1440)
    enable_strategy_crew: bool = Field(default=True)
    enable_macro_calendar_guard: bool = Field(default=True)
    macro_blackout_minutes: int = Field(default=30, ge=5, le=180)

    # Notifications & 2-Way Remote Control (Telegram & Discord)
    telegram_bot_token: str = Field(default="")
    telegram_chat_id: str = Field(default="")
    enable_telegram_commands: bool = Field(default=True)
    discord_webhook_url: str = Field(default="")
    notify_on_trade: bool = Field(default=True)
    notify_on_veto: bool = Field(default=True)
    notify_on_risk_alert: bool = Field(default=True)
    notify_daily_summary: bool = Field(default=True)

    # Portfolio & Deterministic Risk Guardrails
    initial_capital: float = Field(default=10000.0, gt=0.0)
    risk_per_trade_pct: float = Field(default=0.015, gt=0.001, le=0.10)
    max_position_pct: float = Field(default=0.25, gt=0.02, le=0.95)
    max_open_positions: int = Field(default=3, ge=1, le=10)
    atr_sl_mult: float = Field(default=2.0, ge=0.5, le=10.0)
    atr_tp_mult: float = Field(default=3.0, ge=0.5, le=15.0)
    enable_partial_tp: bool = Field(default=True)
    partial_tp_ratio: float = Field(default=0.50, ge=0.10, le=0.80)
    atr_tp1_mult: float = Field(default=1.5, ge=0.5, le=8.0)
    move_sl_to_breakeven_on_tp1: bool = Field(default=True)
    trailing_stop_enabled: bool = Field(default=True)
    trailing_stop_atr_mult: float = Field(default=2.0, ge=0.5, le=10.0)
    max_daily_loss_pct: float = Field(default=0.05, gt=0.005, le=0.50)
    max_total_drawdown_pct: float = Field(default=0.15, gt=0.01, le=0.80)
    fee_rate: float = Field(default=0.001, ge=0.0, le=0.02)
    slippage_rate: float = Field(default=0.0005, ge=0.0, le=0.02)
    poll_interval_seconds: int = Field(default=60, ge=10, le=3600)

    # Production Circuit Breakers & Ops
    max_data_staleness_sec: int = Field(default=300, ge=30, le=3600)
    max_consecutive_losses: int = Field(default=3, ge=1, le=20)
    loss_cooldown_minutes: int = Field(default=120, ge=5, le=1440)
    auto_backup_enabled: bool = Field(default=True)
    backup_keep_count: int = Field(default=7, ge=1, le=60)
    bot_log_json: bool = Field(default=False)

    # Storage paths
    data_dir: Path = Field(default_factory=lambda: PROJECT_ROOT / "data")

    @field_validator("gemini_model")
    @classmethod
    def validate_gemini_model(cls, value: str) -> str:
        clean = value.strip() or "gemini-4-hydrogen"
        if any(clean.startswith(prefix) for prefix in DEPRECATED_MODEL_PREFIXES):
            return "gemini-4-hydrogen"
        return clean

    @property
    def watchlist_symbols(self) -> list[str]:
        items = [normalize_instrument_symbol(s) for s in self.watchlist.split(",") if s.strip()]
        return items or ["BTC/USDT", "ETH/USDT", "SOL/USDT"]

    @property
    def db_path(self) -> Path:
        return self.data_dir / "trading_bot.db"

    @property
    def models_dir(self) -> Path:
        return self.data_dir / "models"

    @property
    def backups_dir(self) -> Path:
        return self.data_dir / "backups"

    @property
    def logs_dir(self) -> Path:
        return self.data_dir / "logs"

    @property
    def has_gemini_key(self) -> bool:
        return bool(self.effective_gemini_key())

    def effective_gemini_key(self) -> str:
        return self.gemini_api_key.strip() or os.environ.get("GEMINI_API_KEY", "").strip()

    def effective_deepseek_key(self) -> str:
        return self.deepseek_api_key.strip() or os.environ.get("DEEPSEEK_API_KEY", "").strip()

    def effective_anthropic_key(self) -> str:
        return self.anthropic_api_key.strip() or os.environ.get("ANTHROPIC_API_KEY", "").strip()

    def effective_groq_key(self) -> str:
        return self.groq_api_key.strip() or os.environ.get("GROQ_API_KEY", "").strip()

    def effective_openrouter_key(self) -> str:
        return self.openrouter_api_key.strip() or os.environ.get("OPENROUTER_API_KEY", "").strip()

    def effective_openai_key(self) -> str:
        return self.openai_api_key.strip() or os.environ.get("OPENAI_API_KEY", "").strip()

    @property
    def ai_provider_order_list(self) -> list[str]:
        seen: list[str] = []
        for raw_item in str(self.ai_provider_order or "").split(","):
            p = raw_item.strip().lower()
            if p in SUPPORTED_AI_PROVIDERS and p not in seen:
                seen.append(p)
        for p in SUPPORTED_AI_PROVIDERS:
            if p not in seen:
                seen.append(p)
        return seen

    @property
    def has_any_ai_key(self) -> bool:
        return any(
            (
                self.effective_gemini_key(),
                self.effective_groq_key(),
                self.effective_openrouter_key(),
                self.effective_deepseek_key(),
                self.effective_anthropic_key(),
                self.effective_openai_key(),
            )
        )

    def effective_testnet_key(self) -> str:
        if self.testnet_exchange == "bybit":
            return (
                self.bybit_testnet_api_key.strip()
                or os.environ.get("BYBIT_TESTNET_API_KEY", "").strip()
                or self.testnet_api_key.strip()
                or os.environ.get("TESTNET_API_KEY", "").strip()
            )
        if self.market_type == "futures":
            fut_key = (
                self.binance_futures_testnet_api_key.strip()
                or os.environ.get("BINANCE_FUTURES_TESTNET_API_KEY", "").strip()
            )
            if fut_key:
                return fut_key
        return (
            self.binance_testnet_api_key.strip()
            or os.environ.get("BINANCE_TESTNET_API_KEY", "").strip()
            or self.testnet_api_key.strip()
            or os.environ.get("TESTNET_API_KEY", "").strip()
        )

    def effective_testnet_secret(self) -> str:
        if self.testnet_exchange == "bybit":
            return (
                self.bybit_testnet_api_secret.strip()
                or os.environ.get("BYBIT_TESTNET_API_SECRET", "").strip()
                or self.testnet_api_secret.strip()
                or os.environ.get("TESTNET_API_SECRET", "").strip()
            )
        if self.market_type == "futures":
            fut_sec = (
                self.binance_futures_testnet_api_secret.strip()
                or os.environ.get("BINANCE_FUTURES_TESTNET_API_SECRET", "").strip()
            )
            if fut_sec:
                return fut_sec
        return (
            self.binance_testnet_api_secret.strip()
            or os.environ.get("BINANCE_TESTNET_API_SECRET", "").strip()
            or self.testnet_api_secret.strip()
            or os.environ.get("TESTNET_API_SECRET", "").strip()
        )

    def effective_live_key(self) -> str:
        return self.live_api_key.strip() or os.environ.get("LIVE_API_KEY", "").strip()

    def effective_live_secret(self) -> str:
        return self.live_api_secret.strip() or os.environ.get("LIVE_API_SECRET", "").strip()

    @property
    def has_testnet_credentials(self) -> bool:
        return bool(self.effective_testnet_key() and self.effective_testnet_secret())

    @property
    def has_live_credentials(self) -> bool:
        return bool(self.effective_live_key() and self.effective_live_secret())

    def effective_telegram_token(self) -> str:
        return self.telegram_bot_token.strip() or os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()

    def effective_telegram_chat_id(self) -> str:
        return self.telegram_chat_id.strip() or os.environ.get("TELEGRAM_CHAT_ID", "").strip()

    def effective_discord_webhook(self) -> str:
        return self.discord_webhook_url.strip() or os.environ.get("DISCORD_WEBHOOK_URL", "").strip()

    @property
    def has_telegram(self) -> bool:
        return bool(self.effective_telegram_token() and self.effective_telegram_chat_id())

    @property
    def has_discord(self) -> bool:
        return bool(self.effective_discord_webhook())

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.models_dir.mkdir(parents=True, exist_ok=True)
        self.backups_dir.mkdir(parents=True, exist_ok=True)
        self.logs_dir.mkdir(parents=True, exist_ok=True)

    def to_public_dict(self) -> dict[str, Any]:
        """Serialize settings without exposing raw API keys, tokens, hashes, or webhook URLs."""
        return {
            "auth_enabled": self.auth_enabled,
            "auth_username": self.auth_username,
            "auth_configured": bool(self.auth_username and self.auth_password_hash),
            "gemini_configured": self.has_gemini_key,
            "any_ai_configured": self.has_any_ai_key,
            "gemini_key_masked": _mask_secret(self.effective_gemini_key()),
            "gemini_model": self.gemini_model,
            "supported_gemini_models": list(SUPPORTED_GEMINI_MODELS),
            "supported_ai_providers": list(SUPPORTED_AI_PROVIDERS),
            "enable_google_search": self.enable_google_search,
            "validation_cooldown_sec": self.validation_cooldown_sec,
            "ai_routing_strategy": self.ai_routing_strategy,
            "ai_provider_order": self.ai_provider_order_list,
            "deepseek_configured": bool(self.effective_deepseek_key()),
            "deepseek_key_masked": _mask_secret(self.effective_deepseek_key()),
            "deepseek_model": self.deepseek_model,
            "anthropic_configured": bool(self.effective_anthropic_key()),
            "anthropic_key_masked": _mask_secret(self.effective_anthropic_key()),
            "anthropic_model": self.anthropic_model,
            "groq_configured": bool(self.effective_groq_key()),
            "groq_key_masked": _mask_secret(self.effective_groq_key()),
            "groq_model": self.groq_model,
            "openrouter_configured": bool(self.effective_openrouter_key()),
            "openrouter_key_masked": _mask_secret(self.effective_openrouter_key()),
            "openrouter_model": self.openrouter_model,
            "openai_configured": bool(self.effective_openai_key()),
            "openai_key_masked": _mask_secret(self.effective_openai_key()),
            "openai_model": self.openai_model,
            "openai_base_url": self.openai_base_url,
            "exchange_id": self.exchange_id,
            "watchlist": self.watchlist_symbols,
            "timeframe": self.timeframe,
            "history_bars": self.history_bars,
            "enable_derivatives_features": self.enable_derivatives_features,
            "enable_ws_market_stream": self.enable_ws_market_stream,
            "enable_user_data_ws": self.enable_user_data_ws,
            "horizon_bars": self.horizon_bars,
            "target_return_pct": self.target_return_pct,
            "buy_prob_threshold": self.buy_prob_threshold,
            "sell_prob_threshold": self.sell_prob_threshold,
            "enable_ensemble_xgb": self.enable_ensemble_xgb,
            "lgbm_weight": self.lgbm_weight,
            "enable_regime_switching": self.enable_regime_switching,
            "labeling_mode": self.labeling_mode,
            "enable_alpha_features": self.enable_alpha_features,
            "enable_prob_calibration": self.enable_prob_calibration,
            "enable_model_quality_gate": self.enable_model_quality_gate,
            "min_model_oos_auc": self.min_model_oos_auc,
            "max_model_brier_score": self.max_model_brier_score,
            "market_type": self.market_type,
            "enable_short_selling": self.enable_short_selling,
            "futures_leverage": self.futures_leverage,
            "futures_margin_mode": self.futures_margin_mode,
            "auto_retrain_enabled": self.auto_retrain_enabled,
            "retrain_interval_days": self.retrain_interval_days,
            "drift_accuracy_drop_pct": self.drift_accuracy_drop_pct,
            "execution_mode": self.execution_mode,
            "testnet_exchange": self.testnet_exchange,
            "testnet_configured": self.has_testnet_credentials,
            "testnet_key_masked": _mask_secret(self.effective_testnet_key()),
            "binance_testnet_configured": bool(
                self.binance_testnet_api_key.strip()
                or os.environ.get("BINANCE_TESTNET_API_KEY", "").strip()
            ),
            "binance_futures_testnet_configured": bool(
                self.binance_futures_testnet_api_key.strip()
                or os.environ.get("BINANCE_FUTURES_TESTNET_API_KEY", "").strip()
            ),
            "bybit_testnet_configured": bool(
                self.bybit_testnet_api_key.strip()
                or os.environ.get("BYBIT_TESTNET_API_KEY", "").strip()
            ),
            "live_trading_armed": self.live_trading_armed,
            "live_exchange": self.live_exchange,
            "live_configured": self.has_live_credentials,
            "live_key_masked": _mask_secret(self.effective_live_key()),
            "live_max_order_usd": self.live_max_order_usd,
            "live_max_total_exposure_usd": self.live_max_total_exposure_usd,
            "order_type": self.order_type,
            "enable_exchange_native_sl_tp": self.enable_exchange_native_sl_tp,
            "max_spread_pct": self.max_spread_pct,
            "enable_auto_scanner": self.enable_auto_scanner,
            "scanner_top_n": self.scanner_top_n,
            "scanner_min_volume_usd": self.scanner_min_volume_usd,
            "scanner_refresh_minutes": self.scanner_refresh_minutes,
            "enable_correlation_guard": self.enable_correlation_guard,
            "max_pair_correlation": self.max_pair_correlation,
            "max_portfolio_heat_pct": self.max_portfolio_heat_pct,
            "enable_bayesian_fusion": self.enable_bayesian_fusion,
            "enable_ev_gate": self.enable_ev_gate,
            "min_ev_edge_pct": self.min_ev_edge_pct,
            "enable_kelly_sizing": self.enable_kelly_sizing,
            "kelly_fraction": self.kelly_fraction,
            "enable_microstructure_vetting": self.enable_microstructure_vetting,
            "vetting_min_depth_usd": self.vetting_min_depth_usd,
            "vetting_max_abs_funding": self.vetting_max_abs_funding,
            "whipsaw_sl_limit": self.whipsaw_sl_limit,
            "whipsaw_cooldown_minutes": self.whipsaw_cooldown_minutes,
            "enable_strategy_crew": self.enable_strategy_crew,
            "enable_macro_calendar_guard": self.enable_macro_calendar_guard,
            "macro_blackout_minutes": self.macro_blackout_minutes,
            "telegram_configured": self.has_telegram,
            "telegram_chat_id": self.effective_telegram_chat_id(),
            "enable_telegram_commands": self.enable_telegram_commands,
            "discord_configured": self.has_discord,
            "discord_webhook_masked": _mask_secret(self.effective_discord_webhook()),
            "notify_on_trade": self.notify_on_trade,
            "notify_on_veto": self.notify_on_veto,
            "notify_on_risk_alert": self.notify_on_risk_alert,
            "notify_daily_summary": self.notify_daily_summary,
            "initial_capital": self.initial_capital,
            "risk_per_trade_pct": self.risk_per_trade_pct,
            "max_position_pct": self.max_position_pct,
            "max_open_positions": self.max_open_positions,
            "atr_sl_mult": self.atr_sl_mult,
            "atr_tp_mult": self.atr_tp_mult,
            "enable_partial_tp": self.enable_partial_tp,
            "partial_tp_ratio": self.partial_tp_ratio,
            "atr_tp1_mult": self.atr_tp1_mult,
            "move_sl_to_breakeven_on_tp1": self.move_sl_to_breakeven_on_tp1,
            "trailing_stop_enabled": self.trailing_stop_enabled,
            "trailing_stop_atr_mult": self.trailing_stop_atr_mult,
            "max_daily_loss_pct": self.max_daily_loss_pct,
            "max_total_drawdown_pct": self.max_total_drawdown_pct,
            "max_data_staleness_sec": self.max_data_staleness_sec,
            "max_consecutive_losses": self.max_consecutive_losses,
            "loss_cooldown_minutes": self.loss_cooldown_minutes,
            "auto_backup_enabled": self.auto_backup_enabled,
            "backup_keep_count": self.backup_keep_count,
            "fee_rate": self.fee_rate,
            "slippage_rate": self.slippage_rate,
            "poll_interval_seconds": self.poll_interval_seconds,
        }


def load_config() -> BotConfig:
    """Load configuration from .env and process environment."""
    if DEFAULT_ENV_PATH.exists():
        load_dotenv(DEFAULT_ENV_PATH, override=False)
    cfg = BotConfig()
    cfg.ensure_dirs()
    return cfg


def persist_env_value(key: str, value: str, env_path: Path = DEFAULT_ENV_PATH) -> None:
    """Safely create or update a single KEY=VALUE line in the local .env file."""
    lines: list[str] = []
    if env_path.exists():
        lines = env_path.read_text(encoding="utf-8").splitlines()

    prefix = f"{key}="
    updated = False
    new_lines: list[str] = []
    for line in lines:
        if line.startswith(prefix):
            new_lines.append(f"{key}={value}")
            updated = True
        else:
            new_lines.append(line)

    if not updated:
        new_lines.append(f"{key}={value}")

    env_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
