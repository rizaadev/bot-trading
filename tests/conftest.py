"""Global pytest fixtures ensuring tests are isolated from local .env credentials."""

from __future__ import annotations

import pytest

from bot.config import BotConfig

_SENSITIVE_ENV_VARS = (
    "EXECUTION_MODE",
    "TESTNET_EXCHANGE",
    "TESTNET_API_KEY",
    "TESTNET_API_SECRET",
    "BINANCE_TESTNET_API_KEY",
    "BINANCE_TESTNET_API_SECRET",
    "BINANCE_FUTURES_TESTNET_API_KEY",
    "BINANCE_FUTURES_TESTNET_API_SECRET",
    "BYBIT_TESTNET_API_KEY",
    "BYBIT_TESTNET_API_SECRET",
    "LIVE_TRADING_ARMED",
    "LIVE_EXCHANGE",
    "LIVE_API_KEY",
    "LIVE_API_SECRET",
    "GEMINI_API_KEY",
    "TELEGRAM_BOT_TOKEN",
    "TELEGRAM_CHAT_ID",
    "DISCORD_WEBHOOK_URL",
    "MARKET_TYPE",
    "ENABLE_SHORT_SELLING",
    "FUTURES_LEVERAGE",
    "AUTH_ENABLED",
    "AUTH_USERNAME",
    "AUTH_PASSWORD_HASH",
    "AUTH_SECRET_KEY",
)


@pytest.fixture(autouse=True)
def isolate_tests_from_dotenv(monkeypatch: pytest.MonkeyPatch) -> None:
    """Prevent pytest runs from loading live/testnet credentials from project .env."""
    monkeypatch.setitem(BotConfig.model_config, "env_file", None)
    for var in _SENSITIVE_ENV_VARS:
        monkeypatch.delenv(var, raising=False)
