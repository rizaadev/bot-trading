"""Comprehensive tests for AegisAI v6.0 upgrades:
1. DynamicPairScanner filtering, ranking & safe watchlist rotation
2. Portfolio Correlation & Risk Heat Guard (block same-side >=0.92, scale 0.5x, allow opposite hedge)
3. Smart Maker Execution (orderbook imbalance, limit-chasing, partial fill merge + IOC fallback, paper fees)
4. Telegram 2-Way Remote Control command router & unauthorized chat rejection
5. FastAPI v6.0 endpoints (/api/health, /api/scanner/run, /api/settings, Binance Futures key routing)
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from bot.ai.gemini_validator import GeminiTradeValidator
from bot.api.server import create_app
from bot.broker.execution import ExecutionBroker
from bot.config import BotConfig
from bot.data.market_data import MarketDataService
from bot.data.news_feed import NewsFeedService
from bot.database import Database
from bot.engine.paper_trader import PaperTradingEngine
from bot.engine.scanner import DynamicPairScanner
from bot.ml.model import SignalModelManager
from bot.notifications.telegram_bot import TelegramCommandBot
from bot.risk.risk_manager import RiskManager, RiskParams


def test_dynamic_pair_scanner_filtering_ranking_and_safe_merge(tmp_path: Path):
    db = Database(tmp_path / "scan.db")
    md = MarketDataService(db=db, offline_mode=True)
    scanner = DynamicPairScanner(market_data=md, min_volume_usd=25_000_000.0, top_n=3)

    injected = {
        "BTC/USDT": {"last": 96000.0, "open": 92000.0, "high": 96500.0, "low": 91800.0, "percentage": 4.35, "quoteVolume": 1_800_000_000.0},
        "SOL/USDT": {"last": 240.0, "open": 225.0, "high": 242.0, "low": 224.0, "percentage": 6.67, "quoteVolume": 700_000_000.0},
        "USDC/USDT": {"last": 1.0, "open": 1.0, "high": 1.001, "low": 0.999, "percentage": 0.01, "quoteVolume": 1_500_000_000.0},
        "ETHUP/USDT": {"last": 12.0, "open": 10.0, "high": 12.5, "low": 9.8, "percentage": 20.0, "quoteVolume": 120_000_000.0},
        "LOWVOL/USDT": {"last": 1.5, "open": 1.2, "high": 1.6, "low": 1.2, "percentage": 25.0, "quoteVolume": 4_000_000.0},
        "BTC/USDT:USDT": {"last": 96000.0, "open": 92000.0, "high": 96500.0, "low": 91800.0, "percentage": 4.35, "quoteVolume": 2_000_000_000.0},
        "ETH/USDT": {"last": 3600.0, "open": 3590.0, "high": 3620.0, "low": 3580.0, "percentage": 0.28, "quoteVolume": 800_000_000.0},
    }
    res = scanner.scan(top_n=2, min_volume_usd=25_000_000.0, injected_tickers=injected)
    syms = [c["symbol"] for c in res["candidates"]]

    assert "USDC/USDT" not in syms
    assert "ETHUP/USDT" not in syms
    assert "LOWVOL/USDT" not in syms
    assert "BTC/USDT:USDT" not in syms
    assert res["qualified_count"] == 3
    assert len(res["recommended_watchlist"]) == 2
    assert syms[0] in ("BTC/USDT", "SOL/USDT")

    merged = DynamicPairScanner.merge_watchlist_safely(
        recommended=["SOL/USDT", "AVAX/USDT", "LINK/USDT"],
        open_position_symbols=["DOGE/USDT"],
        max_size=3,
    )
    assert "DOGE/USDT" in merged
    assert "BTC/USDT" in merged
    assert len(merged) == 3


def test_correlation_guard_blocks_high_same_side_scales_mid_and_allows_hedge():
    rm = RiskManager(
        RiskParams(
            enable_correlation_guard=True,
            max_pair_correlation=0.80,
            max_portfolio_heat_pct=0.06,
        )
    )
    rng = np.random.default_rng(123)
    base_ret = rng.normal(0.0, 0.015, size=80)
    nearly_identical_ret = base_ret + rng.normal(0.0, 0.001, size=80)
    moderate_corr_ret = 0.85 * base_ret + rng.normal(0.0, 0.0085, size=80)

    open_pos = [{"symbol": "BTC/USDT", "side": "LONG", "qty": 0.01, "entry_price": 50000.0, "stop_loss": 49000.0}]
    ret_map = {
        "BTC/USDT": pd.Series(base_ret),
        "ETH/USDT": pd.Series(nearly_identical_ret),
        "SOL/USDT": pd.Series(moderate_corr_ret),
    }

    # Heat = 0.01 * 1000 / 10000 = 0.1% < 6%
    # Case 1: Nearly identical same-side LONG (> 0.87 hard threshold) -> blocked
    res_block = rm.evaluate_correlation_and_heat("ETH/USDT", "LONG", ret_map["ETH/USDT"], open_pos, ret_map, equity=10000.0)
    assert res_block.allowed is False
    assert res_block.size_multiplier == 0.0
    assert res_block.correlated_with == "BTC/USDT"

    # Case 2: Opposite-side SHORT hedge vs correlated BTC LONG -> negative signed correlation -> allowed 1.0x
    res_hedge = rm.evaluate_correlation_and_heat("ETH/USDT", "SHORT", ret_map["ETH/USDT"], open_pos, ret_map, equity=10000.0)
    assert res_hedge.allowed is True
    assert res_hedge.size_multiplier == 1.0

    # Case 3: Moderately high correlation (between 0.80 and 0.87) -> check exact threshold band using synthetic construction
    corr_band_ret = pd.Series(0.84 * base_ret + np.sqrt(1 - 0.84**2) * rng.normal(0.0, 0.015, size=80))
    # Force exact sample correlation around ~0.83 with orthogonal noise
    b_zero = base_ret - base_ret.mean()
    n_vec = rng.normal(0.0, 1.0, size=80)
    n_orth = n_vec - (np.dot(n_vec, b_zero) / np.dot(b_zero, b_zero)) * b_zero
    n_orth = n_orth / np.std(n_orth) * np.std(b_zero)
    exact_083 = 0.83 * b_zero + np.sqrt(1.0 - 0.83**2) * n_orth
    ret_map["AVAX/USDT"] = pd.Series(exact_083)
    res_scale = rm.evaluate_correlation_and_heat("AVAX/USDT", "LONG", ret_map["AVAX/USDT"], open_pos, ret_map, equity=10000.0)
    assert res_scale.allowed is True
    assert res_scale.size_multiplier == 0.5

    # Case 4: Exceeding portfolio risk heat (>= 6%) -> blocked
    heavy_pos = [{"symbol": "BTC/USDT", "side": "LONG", "qty": 0.5, "entry_price": 50000.0, "stop_loss": 48500.0}]
    res_heat = rm.evaluate_correlation_and_heat("LINK/USDT", "LONG", pd.Series(rng.normal(0.0, 0.01, size=80)), heavy_pos, ret_map, equity=10000.0)
    assert res_heat.allowed is False
    assert "heat" in res_heat.reason.lower()


class FakeSmartMakerClient:
    """Mocks orderbook imbalance + partial maker chase + cancel + IOC fallback."""

    def __init__(self, fill_mode: str = "chase_then_fallback") -> None:
        self.fill_mode = fill_mode
        self.created_orders: list[dict[str, Any]] = []
        self.cancelled_orders: list[str] = []

    def load_markets(self) -> dict[str, Any]:
        return {"ETH/USDT": {"limits": {"amount": {"min": 0.001}, "cost": {"min": 5.0}}}}

    def amount_to_precision(self, symbol: str, qty: float) -> str:
        return f"{qty:.4f}"

    def price_to_precision(self, symbol: str, price: float) -> str:
        return f"{price:.2f}"

    def fetch_order_book(self, symbol: str, limit: int = 5) -> dict[str, Any]:
        return {
            "bids": [[3000.0, 10.0], [2999.0, 5.0]],
            "asks": [[3001.5, 4.0], [3002.0, 4.0]],
        }

    def create_order(self, symbol: str, order_type: str, side: str, amount: float, price: float, params: dict[str, Any] | None = None) -> dict[str, Any]:
        oid = f"ord_{len(self.created_orders) + 1}"
        tif = (params or {}).get("timeInForce", "")
        rec = {"id": oid, "type": order_type, "side": side, "amount": amount, "price": price, "tif": tif}
        self.created_orders.append(rec)

        if tif in ("GTX", "PostOnly", "GTC"):
            if self.fill_mode == "full_maker":
                return {"id": oid, "status": "closed", "filled": amount, "average": price, "cost": amount * price}
            if len(self.created_orders) == 1:
                partial = round(amount * 0.4, 4)
                return {"id": oid, "status": "open", "filled": partial, "average": price, "cost": partial * price}
            return {"id": oid, "status": "open", "filled": 0.0, "average": price, "cost": 0.0}

        # IOC fallback closes remaining qty
        return {"id": oid, "status": "closed", "filled": amount, "average": price, "cost": amount * price}

    def fetch_order(self, oid: str, symbol: str) -> dict[str, Any]:
        for o in self.created_orders:
            if o["id"] == oid:
                if oid == "ord_1" and self.fill_mode == "chase_then_fallback":
                    partial = round(o["amount"] * 0.4, 4)
                    return {"id": oid, "status": "open", "filled": partial, "average": o["price"], "cost": partial * o["price"]}
                return {"id": oid, "status": "open", "filled": 0.0, "average": o["price"], "cost": 0.0}
        return {}

    def cancel_order(self, oid: str, symbol: str) -> dict[str, Any]:
        self.cancelled_orders.append(oid)
        return {"id": oid, "status": "canceled"}


def test_smart_maker_execution_chase_fallback_and_paper_fees():
    # 1. Immediate maker fill in Testnet/mock
    c_full = FakeSmartMakerClient(fill_mode="full_maker")
    broker_full = ExecutionBroker(
        mode="EXCHANGE_TESTNET",
        order_type="SMART_MAKER",
        enable_exchange_native_sl_tp=False,
        injected_client=c_full,
        smart_maker_wait_sec=0.0,
        smart_maker_max_chases=2,
    )
    res_full = broker_full.execute_entry("LONG", "ETH/USDT", 1.0, 3001.0, 3002.0, 3.0, 0.5)
    assert res_full.maker_filled is True
    assert res_full.qty == pytest.approx(1.0)
    assert res_full.fill_price == pytest.approx(3000.0)
    assert res_full.ob_imbalance > 0
    assert len(c_full.created_orders) == 1

    # 2. Partial fill (40%) + chase + cancel + IOC fallback (60%)
    c_fb = FakeSmartMakerClient(fill_mode="chase_then_fallback")
    broker_fb = ExecutionBroker(
        mode="EXCHANGE_TESTNET",
        order_type="SMART_MAKER",
        enable_exchange_native_sl_tp=False,
        injected_client=c_fb,
        smart_maker_wait_sec=0.0,
        smart_maker_max_chases=2,
    )
    res_fb = broker_fb.execute_entry("LONG", "ETH/USDT", 1.0, 3001.0, 3002.0, 3.0, 0.5)
    assert res_fb.qty == pytest.approx(1.0, abs=1e-3)
    assert res_fb.maker_filled is False  # 40% < 50% maker
    assert len(c_fb.cancelled_orders) >= 1
    assert c_fb.created_orders[-1]["tif"] == "IOC"

    # 3. PAPER_LOCAL SMART_MAKER applies 40% maker fee and 0 slippage
    broker_paper = ExecutionBroker(mode="PAPER_LOCAL", order_type="SMART_MAKER")
    res_p = broker_paper.execute_entry("LONG", "ETH/USDT", 1.0, 3000.0, 3001.5, 3.0, 1.5)
    assert res_p.maker_filled is True
    assert res_p.fill_price == pytest.approx(3000.0)
    assert res_p.fee == pytest.approx(1.2)
    assert res_p.slippage_cost == 0.0


def test_telegram_2way_bot_commands_and_unauthorized_rejection(tmp_path: Path):
    cfg = BotConfig(data_dir=tmp_path / "tg_data")
    db = Database(cfg.db_path)
    md = MarketDataService(db=db, offline_mode=True)
    engine = PaperTradingEngine(
        config=cfg,
        db=db,
        market_data=md,
        news_feed=NewsFeedService(offline_mode=True),
        model_manager=SignalModelManager(models_dir=cfg.models_dir),
        gemini_validator=GeminiTradeValidator(api_key=""),
        risk_manager=RiskManager(),
    )
    tg = TelegramCommandBot(bot_token="fake_tok:123", allowed_chat_id="777888", enabled=True, engine=engine)

    # Unauthorized chat rejected silently
    r_unauth = asyncio.run(tg.handle_text_command("999000", "/kill"))
    assert r_unauth is None
    assert tg.ignored_unauthorized == 1
    assert db.get_account_state()["kill_switch"] is False

    # Authorized commands
    assert "LIVE STATUS" in (asyncio.run(tg.handle_text_command("777888", "/status")) or "")
    assert "TOP SCANNER" in (asyncio.run(tg.handle_text_command("777888", "/scan")) or "")
    assert "PERFORMANCE" in (asyncio.run(tg.handle_text_command("777888", "/pnl")) or "")

    r_kill = asyncio.run(tg.handle_text_command("777888", "/kill")) or ""
    assert "KILL-SWITCH ACTIVE" in r_kill
    assert db.get_account_state()["kill_switch"] is True

    r_unkill = asyncio.run(tg.handle_text_command("777888", "/unkill")) or ""
    assert "RELEASED" in r_unkill
    assert db.get_account_state()["kill_switch"] is False


def test_api_v6_scanner_settings_and_futures_key_routing(tmp_path: Path):
    cfg = BotConfig(
        data_dir=tmp_path / "v6_api_data",
        auth_enabled=False,
        testnet_exchange="binance",
        market_type="spot",
        binance_testnet_api_key="spot_k",
        binance_testnet_api_secret="spot_s",
        binance_futures_testnet_api_key="fut_k",
        binance_futures_testnet_api_secret="fut_s",
    )
    assert cfg.effective_testnet_key() == "spot_k"
    cfg.market_type = "futures"
    assert cfg.effective_testnet_key() == "fut_k"
    cfg.market_type = "spot"

    app = create_app(config=cfg, offline_mode=True, auth_enabled=False)
    with TestClient(app) as client:
        h = client.get("/api/health")
        assert h.status_code == 200
        assert h.json()["version"] == "7.3"

        upd = client.put(
            "/api/settings",
            json={
                "order_type": "SMART_MAKER",
                "enable_auto_scanner": True,
                "scanner_top_n": 3,
                "scanner_min_volume_usd": 50_000_000.0,
                "enable_correlation_guard": True,
                "max_pair_correlation": 0.82,
                "max_portfolio_heat_pct": 0.05,
                "enable_telegram_commands": False,
            },
        )
        assert upd.status_code == 200
        s = upd.json()
        assert s["order_type"] == "SMART_MAKER"
        assert s["enable_auto_scanner"] is True
        assert s["scanner_top_n"] == 3
        assert s["max_pair_correlation"] == pytest.approx(0.82)
        assert s["enable_telegram_commands"] is False

        scan_resp = client.post(
            "/api/scanner/run",
            json={"top_n": 3, "min_volume_usd": 25_000_000.0, "apply_watchlist": True},
        )
        assert scan_resp.status_code == 200
        scan_data = scan_resp.json()
        assert scan_data["watchlist_applied"] is True
        assert len(scan_data["applied_watchlist"]) >= 3
        assert "BTC/USDT" in scan_data["applied_watchlist"]
