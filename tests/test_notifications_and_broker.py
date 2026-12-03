"""Tests for Telegram/Discord NotificationService and Safe Exchange Testnet ExecutionBroker."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from bot.broker.execution import ExecutionBroker
from bot.notifications.notifier import NotificationService


class FakeHttpClient:
    def __init__(self, status_code: int = 200) -> None:
        self.status_code = status_code
        self.calls: list[tuple[str, dict]] = []

    def post(self, url: str, json: dict, timeout: float = 6.0):
        self.calls.append((url, json))
        return SimpleNamespace(status_code=self.status_code, text="ok")


class FakeTestnetExchange:
    def __init__(self) -> None:
        self.markets = {"BTC/USDT": {}}
        self.orders: list[tuple[str, str, float]] = []

    def amount_to_precision(self, symbol: str, qty: float) -> str:
        return f"{qty:.5f}"

    def fetch_balance(self) -> dict:
        return {"total": {"USDT": 15000.0, "BTC": 0.1}, "free": {"USDT": 14500.0, "BTC": 0.1}}

    def create_market_buy_order(self, symbol: str, qty: float) -> dict:
        self.orders.append(("BUY", symbol, qty))
        return {
            "id": "TN-BUY-1001",
            "status": "closed",
            "filled": qty,
            "average": 65100.0,
            "cost": qty * 65100.0,
            "fee": {"cost": qty * 65100.0 * 0.001, "currency": "USDT"},
        }

    def create_market_sell_order(self, symbol: str, qty: float) -> dict:
        self.orders.append(("SELL", symbol, qty))
        return {
            "id": "TN-SELL-1002",
            "status": "closed",
            "filled": qty,
            "average": 66000.0,
            "cost": qty * 66000.0,
            "fee": {"cost": qty * 66000.0 * 0.001, "currency": "USDT"},
        }


def test_notifier_sends_telegram_and_discord_alerts():
    http = FakeHttpClient(status_code=200)
    notifier = NotificationService(
        telegram_bot_token="123456:TESTTOKEN",
        telegram_chat_id="999999",
        discord_webhook_url="https://discord.com/api/webhooks/123/abc",
        http_client=http,
    )
    res = notifier.notify_entry(
        symbol="BTC/USDT",
        entry_price=65000.0,
        qty=0.05,
        stop_loss=63500.0,
        take_profit=67500.0,
        ml_prob=0.64,
        regime="TRENDING_UP/TREND_FOLLOWING",
        ai_decision="APPROVE",
        broker_mode="PAPER_LOCAL",
        reasoning="Momentum kuat dan funding sehat.",
    )
    assert res is not None
    assert res["telegram"]["sent"] is True
    assert res["discord"]["sent"] is True
    assert len(http.calls) == 2
    assert "api.telegram.org/bot123456:TESTTOKEN/sendMessage" in http.calls[0][0]
    assert "embeds" in http.calls[1][1]


def test_broker_blocks_unsafe_live_mode_and_executes_testnet_orders():
    with pytest.raises(ValueError, match="tidak diizinkan"):
        ExecutionBroker(mode="LIVE_REAL_MONEY")

    fake_ex = FakeTestnetExchange()
    broker = ExecutionBroker(
        mode="EXCHANGE_TESTNET",
        testnet_exchange="binance",
        injected_client=fake_ex,
    )
    conn = broker.test_testnet_connection()
    assert conn["connected"] is True
    assert conn["sandbox_verified"] is True
    assert conn["balances"]["USDT"]["free"] == 14500.0

    buy_fill = broker.execute_buy("BTC/USDT", 0.0312345, 65050.0, 65080.0, 2.0, 1.0)
    assert buy_fill.broker_mode == "EXCHANGE_TESTNET"
    assert buy_fill.exchange_order_id == "TN-BUY-1001"
    assert buy_fill.fill_price == 65100.0

    sell_fill = broker.execute_sell("BTC/USDT", buy_fill.qty, 66020.0, 65990.0, 2.0, 1.0)
    assert sell_fill.exchange_order_id == "TN-SELL-1002"
    assert sell_fill.fill_price == 66000.0
    assert len(fake_ex.orders) == 2
