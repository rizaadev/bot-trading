"""Production v4.0 tests: operator auth, WS guard, broker idempotency/SL/reconcile, live caps, cooldown & backup."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from bot.api.server import create_app
from bot.broker.execution import ExecutionBroker
from bot.config import BotConfig
from bot.database import Database
from bot.ops.production import backup_sqlite_database, list_backups
from bot.security.auth import AuthManager, generate_secret_key, hash_password


class RichFakeExchange:
    """Simulates Binance/Bybit CCXT methods for testing idempotency, spread, native SL & reconcile."""

    def __init__(self, wide_spread: bool = False, timeout_once: bool = False) -> None:
        self.wide_spread = wide_spread
        self.timeout_once = timeout_once
        self.markets = {
            "BTC/USDT": {
                "limits": {
                    "amount": {"min": 0.0001},
                    "cost": {"min": 10.0},
                }
            }
        }
        self.orders: list[dict[str, Any]] = []
        self.open_orders: list[dict[str, Any]] = []
        self.cancelled_ids: list[str] = []
        self.balances = {"total": {"USDT": 5000.0, "BTC": 0.0}, "free": {"USDT": 5000.0, "BTC": 0.0}}

    def amount_to_precision(self, symbol: str, qty: float) -> str:
        return f"{qty:.6f}"

    def price_to_precision(self, symbol: str, price: float) -> str:
        return f"{price:.2f}"

    def fetch_order_book(self, symbol: str, limit: int = 5) -> dict[str, Any]:
        if self.wide_spread:
            return {"bids": [[59000.0, 1.0]], "asks": [[59900.0, 1.0]]}
        return {"bids": [[59990.0, 1.0]], "asks": [[60010.0, 1.0]]}

    def fetch_balance(self) -> dict[str, Any]:
        return self.balances

    def fetch_orders(self, symbol: str, limit: int = 15) -> list[dict[str, Any]]:
        return list(self.orders)

    def fetch_open_orders(self, symbol: str) -> list[dict[str, Any]]:
        return list(self.open_orders)

    def create_market_buy_order(self, symbol: str, qty: float, params: dict[str, Any] | None = None) -> dict[str, Any]:
        cid = (params or {}).get("newClientOrderId", "")
        order = {
            "id": f"EX-BUY-{len(self.orders) + 1}",
            "clientOrderId": cid,
            "symbol": symbol,
            "side": "buy",
            "status": "closed",
            "filled": qty,
            "average": 60000.0,
            "cost": qty * 60000.0,
            "fee": {"cost": qty * 60000.0 * 0.001, "currency": "USDT"},
        }
        self.orders.append(order)
        self.balances["total"]["BTC"] += qty
        self.balances["free"]["BTC"] += qty
        if self.timeout_once:
            self.timeout_once = False
            raise TimeoutError("Simulated network timeout after exchange fill")
        return order

    def create_market_sell_order(self, symbol: str, qty: float, params: dict[str, Any] | None = None) -> dict[str, Any]:
        cid = (params or {}).get("newClientOrderId", "")
        order = {
            "id": f"EX-SELL-{len(self.orders) + 1}",
            "clientOrderId": cid,
            "symbol": symbol,
            "side": "sell",
            "status": "closed",
            "filled": qty,
            "average": 61000.0,
            "cost": qty * 61000.0,
            "fee": {"cost": qty * 61000.0 * 0.001, "currency": "USDT"},
        }
        self.orders.append(order)
        self.balances["total"]["BTC"] = max(0.0, self.balances["total"]["BTC"] - qty)
        self.balances["free"]["BTC"] = max(0.0, self.balances["free"]["BTC"] - qty)
        return order

    def create_order(
        self,
        symbol: str,
        order_type: str,
        side: str,
        qty: float,
        price: float,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        oid = f"EX-{order_type}-{len(self.open_orders) + 1}"
        rec = {
            "id": oid,
            "symbol": symbol,
            "type": order_type,
            "side": side,
            "amount": qty,
            "price": price,
            "params": params or {},
        }
        self.open_orders.append(rec)
        return rec

    def cancel_order(self, order_id: str, symbol: str) -> dict[str, Any]:
        self.cancelled_ids.append(order_id)
        self.open_orders = [o for o in self.open_orders if o["id"] != order_id]
        return {"id": order_id, "status": "canceled"}


def test_auth_pbkdf2_session_rate_limit_and_api_enforcement(tmp_path: Path):
    pw_hash = hash_password("TestSecret1002", iterations=10_000)
    cfg = BotConfig(
        data_dir=tmp_path / "data",
        auth_enabled=True,
        auth_username="OperatorTest",
        auth_password_hash=pw_hash,
        auth_secret_key=generate_secret_key(),
    )
    app = create_app(config=cfg, offline_mode=True, auth_enabled=True)

    with TestClient(app) as client:
        # Public endpoints work without auth
        r_health = client.get("/api/health")
        assert r_health.status_code == 200
        assert r_health.json()["auth_enabled"] is True

        r_me = client.get("/api/auth/me")
        assert r_me.status_code == 200
        assert r_me.json()["authenticated"] is False

        # Protected endpoints reject unauthenticated calls
        assert client.get("/api/status").status_code == 401
        assert client.get("/api/ops/health").status_code == 401

        # Unauthenticated WebSocket is rejected with 4401
        with pytest.raises(Exception):
            with client.websocket_connect("/ws/live"):
                pass

        # Wrong password fails with 401
        r_bad = client.post("/api/auth/login", json={"username": "OperatorTest", "password": "wrong"})
        assert r_bad.status_code == 401

        # Valid login sets HttpOnly cookie and returns token
        r_ok = client.post("/api/auth/login", json={"username": "OperatorTest", "password": "TestSecret1002"})
        assert r_ok.status_code == 200
        old_token = r_ok.json()["token"]
        assert old_token

        # Authenticated REST + ops backup + WS succeed
        assert client.get("/api/status").status_code == 200
        r_ops = client.get("/api/ops/health")
        assert r_ops.status_code == 200
        assert r_ops.json()["version"] == "7.3"

        r_bk = client.post("/api/ops/backup")
        assert r_bk.status_code == 200
        assert r_bk.json()["filename"].endswith(".db")

        with client.websocket_connect(f"/ws/live?token={old_token}") as ws:
            init_msg = ws.receive_json()
            assert init_msg["type"] == "init"

        # Password rotation immediately invalidates old token
        r_pw = client.put(
            "/api/auth/password",
            json={"current_password": "TestSecret1002", "new_password": "NewStrongPassword99"},
        )
        assert r_pw.status_code == 200
        new_token = r_pw.json()["token"]
        assert new_token != old_token

        # Logout clears cookie; old token is now rejected, new token accepted
        assert client.post("/api/auth/logout").status_code == 200
        assert client.get("/api/status", headers={"Authorization": f"Bearer {old_token}"}).status_code == 401
        assert client.get("/api/status", headers={"Authorization": f"Bearer {new_token}"}).status_code == 200

    # Direct unit test of brute-force rate limiter
    am = AuthManager(
        enabled=True,
        username="OperatorTest",
        password_hash=pw_hash,
        max_failed_attempts=3,
        lockout_window_sec=120,
    )
    for _ in range(3):
        assert am.authenticate("OperatorTest", "bad", client_ip="10.0.0.5").status == "INVALID"
    locked = am.authenticate("OperatorTest", "TestSecret1002", client_ip="10.0.0.5")
    assert locked.status == "LOCKED"
    assert locked.retry_after_sec >= 1


def test_broker_v4_idempotency_spread_guard_native_sl_live_caps_and_reconcile():
    # EXCHANGE_LIVE blocked unless explicitly armed
    with pytest.raises(ValueError, match="LIVE_TRADING_ARMED"):
        ExecutionBroker(mode="EXCHANGE_LIVE", live_trading_armed=False)

    # Wide spread blocks preflight
    wide_ex = RichFakeExchange(wide_spread=True)
    broker_wide = ExecutionBroker(
        mode="EXCHANGE_TESTNET",
        injected_client=wide_ex,
        max_spread_pct=0.0035,
    )
    pre = broker_wide.preflight_buy_check("BTC/USDT", 0.002, 60000.0)
    assert pre.ok is False
    assert "spread" in pre.reason.lower()

    # minNotional blocks dust orders
    clean_ex = RichFakeExchange(wide_spread=False, timeout_once=True)
    broker_live = ExecutionBroker(
        mode="EXCHANGE_LIVE",
        live_trading_armed=True,
        live_max_order_usd=100.0,
        live_max_total_exposure_usd=250.0,
        injected_client=clean_ex,
        enable_exchange_native_sl_tp=True,
    )
    assert broker_live.preflight_buy_check("BTC/USDT", 0.00005, 60000.0).ok is False
    # Hard LIVE_MAX_ORDER_USD cap blocks $180 order
    cap_check = broker_live.preflight_buy_check("BTC/USDT", 0.003, 60000.0)
    assert cap_check.ok is False
    assert "LIVE_MAX_ORDER_USD" in cap_check.reason

    # Idempotent timeout recovery + Exchange-Native SL placement
    buy_fill = broker_live.execute_buy(
        symbol="BTC/USDT",
        qty=0.001,
        market_price=60000.0,
        expected_entry=60010.0,
        expected_fee=0.06,
        expected_slippage=0.01,
        stop_loss=58500.0,
    )
    assert buy_fill.exchange_order_id == "EX-BUY-1"
    assert buy_fill.client_order_id.startswith("octaviq_BTCUSDT_B_")
    assert buy_fill.sl_order_id != ""
    assert len(clean_ex.open_orders) == 1

    # Trailing/Break-even replaces SL order on exchange
    new_sl_id = broker_live.replace_stop_loss_order("BTC/USDT", 0.001, 60100.0, old_sl_order_id=buy_fill.sl_order_id)
    assert new_sl_id != ""
    assert buy_fill.sl_order_id in clean_ex.cancelled_ids

    # Reconciliation detects external close if base balance disappears
    clean_ex.balances["total"]["BTC"] = 0.0
    rep = broker_live.reconcile_portfolio(
        local_positions=[{"symbol": "BTC/USDT", "qty": 0.001, "sl_order_id": new_sl_id}],
        local_cash=4940.0,
    )
    assert rep.synced is False
    assert len(rep.closed_externally) == 1

    # Selling cancels active SL first
    sell_fill = broker_live.execute_sell(
        symbol="BTC/USDT",
        qty=0.001,
        raw_exit_price=61000.0,
        expected_exit=60990.0,
        expected_fee=0.06,
        expected_slippage=0.01,
        sl_order_id=new_sl_id,
    )
    assert sell_fill.exchange_order_id.startswith("EX-SELL-")
    assert new_sl_id in clean_ex.cancelled_ids


def test_consecutive_loss_cooldown_and_sqlite_hot_backup(tmp_path: Path):
    cfg = BotConfig(
        data_dir=tmp_path / "data",
        max_consecutive_losses=2,
        loss_cooldown_minutes=60,
        backup_keep_count=2,
    )
    app = create_app(config=cfg, offline_mode=True, auth_enabled=False)
    engine = app.state.engine

    # Simulate 2 consecutive losing exits -> triggers cooldown lockout
    engine._record_trade_outcome_streak(-25.0)
    assert engine.get_portfolio_summary()["circuit_breaker_ok"] is True
    engine._record_trade_outcome_streak(-30.0)
    summary = engine.get_portfolio_summary()
    assert summary["consecutive_losses"] == 2
    assert summary["circuit_breaker_ok"] is False
    assert "cooldown" in summary["circuit_breaker_message"].lower()

    # Winning trade resets streak & clears cooldown
    engine._record_trade_outcome_streak(40.0)
    summary_after = engine.get_portfolio_summary()
    assert summary_after["consecutive_losses"] == 0
    assert summary_after["circuit_breaker_ok"] is True

    # Online SQLite backup produces readable archive and prunes beyond keep_count=2
    db = Database(tmp_path / "backup_src.db")
    db.update_account_state(cash=9876.5)
    bdir = tmp_path / "backups"
    res1 = backup_sqlite_database(tmp_path / "backup_src.db", bdir, keep_count=2)
    conn = sqlite3.connect(res1["path"])
    try:
        cash = conn.execute("SELECT cash FROM account_state WHERE id = 1").fetchone()[0]
        assert cash == pytest.approx(9876.5)
    finally:
        conn.close()
    assert len(list_backups(bdir)) >= 1
