"""Comprehensive tests for AegisAI v5.0 upgrades:
1. Alpha ML features (46 causal features + BTC cross-asset merge)
2. Triple-Barrier labeling + Out-of-Fold Platt probability calibration
3. Private Exchange User Data WebSocket parsers & engine instant fill sync
4. Perpetual Futures Short selling, isolated leverage, RiskManager & Backtester
5. API v5.0 settings persistence & health version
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
from bot.data.market_data import MarketDataService, generate_synthetic_ohlcv
from bot.data.news_feed import NewsFeedService
from bot.data.user_ws_stream import (
    UserExecutionEvent,
    parse_binance_futures_event,
    parse_binance_spot_event,
    parse_bybit_private_event,
)
from bot.database import Database
from bot.engine.backtester import simulate_oos_backtest
from bot.engine.paper_trader import PaperTradingEngine
from bot.features.indicators import (
    ALL_FEATURE_COLUMNS,
    ALPHA_MTF_FEATURE_COLUMNS,
    FEATURE_COLUMNS,
    build_feature_frame,
    merge_btc_context_causal,
)
from bot.ml.model import MLSignalSnapshot, SignalModelManager, create_triple_barrier_labels
from bot.risk.risk_manager import RiskManager, RiskParams


def test_alpha_features_46_strictly_causal_and_btc_merge():
    assert len(FEATURE_COLUMNS) == 36
    assert len(ALPHA_MTF_FEATURE_COLUMNS) == 10
    assert len(ALL_FEATURE_COLUMNS) == 46

    eth_df = generate_synthetic_ohlcv(bars=600, start_price=3000.0, seed=7)
    btc_df = generate_synthetic_ohlcv(bars=600, start_price=65000.0, seed=11)

    merged_orig = merge_btc_context_causal(eth_df, btc_df)
    feat_orig = build_feature_frame(merged_orig)
    for col in ALL_FEATURE_COLUMNS:
        assert col in feat_orig.columns

    # Strict causality: perturbing future ETH & BTC bars after cutoff must not alter prior rows
    cutoff = 420
    eth_mod = eth_df.copy()
    btc_mod = btc_df.copy()
    eth_mod.loc[cutoff:, "close"] *= 1.85
    eth_mod.loc[cutoff:, "high"] *= 1.90
    eth_mod.loc[cutoff:, "low"] *= 1.75
    btc_mod.loc[cutoff:, "close"] *= 0.55

    merged_mod = merge_btc_context_causal(eth_mod, btc_mod)
    feat_mod = build_feature_frame(merged_mod)

    np.testing.assert_allclose(
        feat_orig.loc[: cutoff - 1, ALL_FEATURE_COLUMNS].to_numpy(dtype=float),
        feat_mod.loc[: cutoff - 1, ALL_FEATURE_COLUMNS].to_numpy(dtype=float),
        rtol=0.0,
        atol=1e-12,
        equal_nan=True,
    )


def test_triple_barrier_labels_tp_sl_and_timeout():
    n = 15
    close = np.array([100.0] * n, dtype=float)
    high = np.array([100.5] * n, dtype=float)
    low = np.array([99.5] * n, dtype=float)
    atr = np.array([1.0] * n, dtype=float)

    # Bar 0: hits upper barrier (+2.0 ATR = 102.0) on bar 2 before lower (-1.5 ATR = 98.5)
    high[2] = 103.0
    # Bar 4: hits lower barrier (-1.5 ATR = 98.5) on bar 5 first
    low[5] = 98.0
    # Bar 8: vertical timeout with net positive drift (close[12] > close[8])
    close[12] = 101.2

    df = pd.DataFrame({"close": close, "high": high, "low": low, "atr_14": atr})
    labels = create_triple_barrier_labels(df, max_holding_bars=4, tp_atr_mult=2.0, sl_atr_mult=1.5)

    assert labels.iloc[0] == 1.0
    assert labels.iloc[4] == 0.0
    assert labels.iloc[8] == 1.0
    assert pd.isna(labels.iloc[-1])


def test_calibrated_signal_manager_with_alpha_features(tmp_path: Path):
    eth_df = generate_synthetic_ohlcv(bars=700, start_price=2800.0, seed=42)
    # Inject smooth multi-bar trend waves so OOS ensemble signal is learnable for Platt calibration
    t_idx = np.arange(len(eth_df), dtype=float)
    wave = np.exp(0.08 * np.sin(t_idx / 16.0))
    for col in ("open", "high", "low", "close"):
        eth_df[col] = eth_df[col] * wave
    btc_df = generate_synthetic_ohlcv(bars=700, start_price=62000.0, seed=99)

    mgr = SignalModelManager(
        models_dir=tmp_path / "models",
        horizon_bars=4,
        labeling_mode="triple_barrier",
        enable_alpha_features=True,
        enable_prob_calibration=True,
        tp_atr_mult=2.0,
        sl_atr_mult=1.5,
    )
    wf = mgr.train_walk_forward("ETH/USDT", "1h", eth_df, n_splits=4, save=True, btc_df=btc_df)

    assert wf.model_path is not None and wf.model_path.exists()
    assert wf.metrics["feature_count"] == 46
    assert wf.metrics["labeling_mode"] == "triple_barrier"
    assert wf.metrics["calibrated"] is True
    assert 0.0 <= wf.metrics["oos_brier_score"] <= 1.0
    assert len(wf.feature_columns) == 46
    assert len(wf.top_features) == 12

    snap = mgr.predict_latest("ETH/USDT", "1h", eth_df, auto_train=False, btc_df=btc_df)
    assert 0.0 <= snap.prob_up <= 1.0
    assert 0.0 <= snap.meta_confidence <= 1.0
    assert snap.calibrated is True


def test_user_ws_parsers_and_engine_instant_close(tmp_path: Path):
    spot_exec = parse_binance_spot_event(
        {
            "e": "executionReport",
            "E": 1700000001000,
            "s": "BTCUSDT",
            "S": "SELL",
            "o": "STOP_LOSS_LIMIT",
            "X": "FILLED",
            "i": 99123,
            "c": "aegis_sl_1",
            "z": "0.05",
            "l": "0.05",
            "Z": "2950.0",
            "L": "59000.0",
            "n": "2.95",
            "N": "USDT",
        }
    )
    assert spot_exec is not None
    assert spot_exec.event_type == "ORDER_UPDATE"
    assert spot_exec.symbol == "BTC/USDT"
    assert spot_exec.status == "FILLED"
    assert spot_exec.avg_price == pytest.approx(59000.0)

    fut_order = parse_binance_futures_event(
        {
            "e": "ORDER_TRADE_UPDATE",
            "E": 1700000002000,
            "o": {
                "s": "ETHUSDT",
                "S": "BUY",
                "o": "STOP_MARKET",
                "X": "FILLED",
                "i": 778899,
                "c": "aegis_short_sl",
                "z": "1.5",
                "l": "1.5",
                "ap": "3120.0",
                "n": "1.20",
                "N": "USDT",
            },
        }
    )
    assert fut_order is not None
    assert fut_order.symbol == "ETH/USDT"
    assert fut_order.order_type == "STOP_MARKET"
    assert fut_order.side == "BUY"

    fut_bal = parse_binance_futures_event(
        {"e": "ACCOUNT_UPDATE", "E": 1700000003000, "a": {"B": [{"a": "USDT", "wb": "5200.5", "cw": "4800.0"}]}}
    )
    assert fut_bal is not None and fut_bal.event_type == "BALANCE_UPDATE"
    assert fut_bal.usdt_free == pytest.approx(4800.0)
    assert fut_bal.usdt_total == pytest.approx(5200.5)

    bybit_evs = parse_bybit_private_event(
        {
            "topic": "execution",
            "data": [
                {
                    "symbol": "SOLUSDT",
                    "side": "Buy",
                    "orderId": "bb-101",
                    "orderLinkId": "aegis_bb_1",
                    "orderType": "Market",
                    "execQty": "10",
                    "execPrice": "140.5",
                    "execFee": "0.56",
                    "feeCurrency": "USDT",
                    "leavesQty": "0",
                    "execTime": "1700000004000",
                }
            ],
        }
    )
    assert len(bybit_evs) == 1
    assert bybit_evs[0].symbol == "SOL/USDT"
    assert bybit_evs[0].status == "FILLED"

    # Verify engine closes open LONG locally without placing duplicate broker exit on User WS STOP fill
    cfg = BotConfig(
        data_dir=tmp_path / "data",
        market_type="futures",
        enable_user_data_ws=True,
    )
    db = Database(cfg.db_path)
    db.upsert_position(
        symbol="BTC/USDT",
        qty=0.1,
        entry_price=60000.0,
        stop_loss=58500.0,
        take_profit=63000.0,
        highest_price=60500.0,
        atr_at_entry=500.0,
        broker_mode="EXCHANGE_TESTNET",
        side="LONG",
        leverage=2,
        margin_used=3000.0,
        liquidation_price=33000.0,
    )
    db.update_account_state(cash=7000.0)
    md = MarketDataService(db=db, offline_mode=True)
    engine = PaperTradingEngine(
        config=cfg,
        db=db,
        market_data=md,
        news_feed=NewsFeedService(offline_mode=True),
        model_manager=SignalModelManager(models_dir=cfg.models_dir),
        gemini_validator=GeminiTradeValidator(api_key=""),
        risk_manager=RiskManager(RiskParams(market_type="futures", leverage=2)),
    )
    asyncio.run(
        engine._on_user_ws_event(
            UserExecutionEvent(
                event_type="ORDER_UPDATE",
                exchange="binance",
                symbol="BTC/USDT",
                side="SELL",
                order_id="EX-SL-999",
                order_type="STOP_MARKET",
                status="FILLED",
                filled_qty=0.1,
                last_fill_qty=0.1,
                avg_price=58500.0,
            )
        )
    )
    assert db.get_position("BTC/USDT") is None
    trades = db.get_trades(limit=5)
    assert len(trades) == 1
    assert trades[0]["reason"] == "STOP_LOSS_EXCHANGE_WS"
    assert trades[0]["exchange_order_id"] == "EX-SL-999"


class FakeFuturesExchange:
    """Minimal ccxt-compatible Futures sandbox mock capturing reduceOnly SL and leverage calls."""

    def __init__(self) -> None:
        self.markets_loaded = False
        self.margin_mode_calls: list[tuple[str, str]] = []
        self.leverage_calls: list[tuple[int, str]] = []
        self.orders: list[dict[str, Any]] = []

    def load_markets(self) -> dict[str, Any]:
        self.markets_loaded = True
        return {"BTC/USDT": {"limits": {"cost": {"min": 10.0}, "amount": {"min": 0.0001}}}}

    def set_margin_mode(self, mode: str, symbol: str) -> None:
        self.margin_mode_calls.append((mode, symbol))

    def set_leverage(self, lev: int, symbol: str) -> None:
        self.leverage_calls.append((lev, symbol))

    def fetch_order_book(self, symbol: str, limit: int = 5) -> dict[str, Any]:
        return {"bids": [[60000.0, 5.0]], "asks": [[60010.0, 5.0]]}

    def amount_to_precision(self, symbol: str, qty: float) -> str:
        return f"{qty:.6f}"

    def price_to_precision(self, symbol: str, price: float) -> str:
        return f"{price:.2f}"

    def create_market_buy_order(
        self, symbol: str, amount: float, params: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        return self.create_order(symbol, "market", "buy", amount, None, params)

    def create_market_sell_order(
        self, symbol: str, amount: float, params: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        return self.create_order(symbol, "market", "sell", amount, None, params)

    def create_order(
        self,
        symbol: str,
        order_type: str,
        side: str,
        amount: float,
        price: float | None = None,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        oid = f"FUT-{len(self.orders) + 1}"
        rec = {
            "id": oid,
            "symbol": symbol,
            "type": order_type,
            "side": side,
            "amount": amount,
            "price": price,
            "params": params or {},
        }
        self.orders.append(rec)
        return {
            "id": oid,
            "filled": amount,
            "average": 60000.0,
            "cost": amount * 60000.0,
            "fee": {"cost": amount * 60000.0 * 0.0004, "currency": "USDT"},
            "status": "closed",
        }

    def cancel_order(self, oid: str, symbol: str) -> None:
        return None


def test_risk_short_backtester_broker_and_engine_futures_short(tmp_path: Path):
    # 1. RiskManager liquidation guard & symmetric short lifecycle
    rm_unsafe = RiskManager(
        RiskParams(market_type="futures", enable_short_selling=True, leverage=5, atr_sl_mult=2.0)
    )
    # Huge ATR pushes SL >= 5x liquidation price (18% above entry) -> rejected safely
    bad_plan = rm_unsafe.plan_short_entry(
        symbol="BTC/USDT",
        market_price=60000.0,
        atr=6500.0,
        cash=10000.0,
        equity=10000.0,
        peak_equity=10000.0,
        day_start_equity=10000.0,
        open_positions_count=0,
    )
    assert bad_plan.approved is False
    assert "likuidasi" in bad_plan.reason.lower()

    rm = RiskManager(
        RiskParams(
            market_type="futures",
            enable_short_selling=True,
            leverage=3,
            atr_sl_mult=2.0,
            atr_tp_mult=3.0,
            enable_partial_tp=True,
            atr_tp1_mult=1.5,
        )
    )
    plan = rm.plan_short_entry(
        symbol="ETH/USDT",
        market_price=3000.0,
        atr=30.0,
        cash=10000.0,
        equity=10000.0,
        peak_equity=10000.0,
        day_start_equity=10000.0,
        open_positions_count=0,
    )
    assert plan.approved is True
    assert plan.side == "SHORT"
    assert plan.leverage == 3
    assert plan.stop_loss > plan.entry_price > plan.tp1_price > plan.take_profit
    assert plan.liquidation_price > plan.stop_loss

    # Partial TP1 moves SL down to break-even
    pt = rm.evaluate_partial_tp1(
        entry_price=plan.entry_price,
        current_stop_loss=plan.stop_loss,
        tp1_price=plan.tp1_price,
        tp1_hit=False,
        qty=plan.qty,
        bar_high=plan.entry_price,
        side="SHORT",
        bar_low=plan.tp1_price - 5.0,
    )
    assert pt.triggered is True
    assert pt.new_stop_loss < plan.entry_price

    # Backtester allow_short profits in a monotonic downtrend
    n = 40
    idx = pd.date_range("2025-01-01", periods=n, freq="1h", tz="UTC")
    closes = np.linspace(4000.0, 3200.0, n)
    bt_df = pd.DataFrame(
        {
            "timestamp": (idx.astype("int64") // 10**6),
            "datetime": idx,
            "open": closes + 5.0,
            "high": closes + 15.0,
            "low": closes - 15.0,
            "close": closes,
            "volume": np.full(n, 500.0),
            "atr_14": np.full(n, 25.0),
            "adx_14_raw": np.full(n, 32.0),
            "rsi_14": np.full(n, 38.0),
        }
    )
    oos_probs = pd.Series(np.full(n, 0.25), index=bt_df.index)
    bt_report = simulate_oos_backtest(
        symbol="ETH/USDT",
        timeframe="1h",
        featured_df=bt_df,
        oos_probabilities=oos_probs,
        initial_capital=10000.0,
        buy_prob_threshold=0.56,
        sell_prob_threshold=0.42,
        risk_params=RiskParams(market_type="futures", enable_short_selling=True, leverage=2, atr_tp_mult=3.0),
        allow_short=True,
    )
    assert bt_report.total_trades >= 1
    assert any(t["side"] == "SHORT" and t["realized_pnl"] > 0 for t in bt_report.trades)

    # 2. ExecutionBroker places Futures SHORT entry + STOP_MARKET reduceOnly SL
    fake_fut = FakeFuturesExchange()
    broker = ExecutionBroker(
        mode="EXCHANGE_TESTNET",
        injected_client=fake_fut,
        market_type="futures",
        futures_leverage=3,
        enable_exchange_native_sl_tp=True,
    )
    entry_fill = broker.execute_entry(
        pos_side="SHORT",
        symbol="BTC/USDT",
        qty=0.05,
        market_price=60000.0,
        expected_entry=59970.0,
        expected_fee=3.0,
        expected_slippage=1.5,
        stop_loss=61500.0,
        take_profit=57000.0,
    )
    assert entry_fill.side == "SELL"
    assert ("isolated", "BTC/USDT") in fake_fut.margin_mode_calls
    assert (3, "BTC/USDT") in fake_fut.leverage_calls
    sl_ord = [o for o in fake_fut.orders if o["type"] == "STOP_MARKET"]
    assert len(sl_ord) == 1
    assert sl_ord[0]["side"] == "buy"
    assert sl_ord[0]["params"].get("reduceOnly") is True

    # 3. PaperTradingEngine opens SHORT on ML SELL & closes profitably when price drops
    cfg = BotConfig(
        data_dir=tmp_path / "eng_data",
        market_type="futures",
        enable_short_selling=True,
        futures_leverage=3,
        enable_alpha_features=False,
    )
    db = Database(cfg.db_path)
    md = MarketDataService(db=db, offline_mode=True)

    class ForcedShortModelManager(SignalModelManager):
        def load_bundle(self, symbol: str, timeframe: str) -> dict[str, Any] | None:
            return {"metrics": {"oos_roc_auc": 0.65}}

        def predict_latest(
            self,
            symbol: str,
            timeframe: str,
            ohlcv_df: pd.DataFrame,
            auto_train: bool = True,
            btc_df: pd.DataFrame | None = None,
        ) -> MLSignalSnapshot:
            px = float(ohlcv_df.iloc[-1]["close"])
            return MLSignalSnapshot(
                symbol=symbol,
                timeframe=timeframe,
                price=px,
                prob_up=0.22,
                signal="SELL",
                confidence=0.78,
                atr=max(px * 0.01, 10.0),
                bar_timestamp=int(ohlcv_df.iloc[-1]["timestamp"]),
                technicals={"close": px, "rsi_14": 34.0, "adx_14": 31.0},
                model_metrics={"oos_roc_auc": 0.65},
                regime="TRENDING_DOWN",
                active_strategy="MOMENTUM_TREND",
                meta_confidence=0.56,
                calibrated=True,
            )

    eng_rm = RiskManager(
        RiskParams(
            market_type="futures",
            enable_short_selling=True,
            leverage=3,
            atr_sl_mult=2.0,
            atr_tp_mult=3.0,
        )
    )
    engine = PaperTradingEngine(
        config=cfg,
        db=db,
        market_data=md,
        news_feed=NewsFeedService(offline_mode=True),
        model_manager=ForcedShortModelManager(models_dir=cfg.models_dir),
        gemini_validator=GeminiTradeValidator(api_key=""),
        risk_manager=eng_rm,
    )
    res = engine._run_cycle_sync(symbols=["BTC/USDT"], log_neutral=True, force_ai=False)
    assert any(ev.get("action") == "SHORT_OPENED" for ev in res["events"])
    pos = db.get_position("BTC/USDT")
    assert pos is not None
    assert pos["side"] == "SHORT"
    assert pos["leverage"] == 3

    # Close SHORT below entry price -> net positive PnL and cash >= initial_capital - small fees + profit
    close_info = engine._close_position_sync(pos, raw_exit_price=pos["entry_price"] * 0.94, reason="TAKE_PROFIT")
    assert close_info["side"] == "SHORT"
    assert close_info["realized_pnl"] > 0
    assert db.get_account_state()["cash"] > cfg.initial_capital


def test_api_v5_settings_and_health(tmp_path: Path):
    cfg = BotConfig(data_dir=tmp_path / "api_data", auth_enabled=False)
    app = create_app(config=cfg, offline_mode=True, auth_enabled=False)
    with TestClient(app) as client:
        h = client.get("/api/health")
        assert h.status_code == 200
        assert h.json()["version"] == "7.3"

        upd = client.put(
            "/api/settings",
            json={
                "market_type": "futures",
                "enable_short_selling": True,
                "futures_leverage": 3,
                "labeling_mode": "triple_barrier",
                "enable_alpha_features": True,
                "enable_prob_calibration": True,
                "enable_user_data_ws": False,
            },
        )
        assert upd.status_code == 200
        data = upd.json()
        assert data["market_type"] == "futures"
        assert data["enable_short_selling"] is True
        assert data["futures_leverage"] == 3
        assert data["labeling_mode"] == "triple_barrier"
        assert data["enable_alpha_features"] is True
        assert data["enable_prob_calibration"] is True
        assert data["enable_user_data_ws"] is False


def test_ws_api_v3_event_unwrap_and_per_exchange_testnet_key_routing():
    wrapped = {
        "subscriptionId": 0,
        "event": {
            "e": "executionReport",
            "E": 1700000010000,
            "s": "ETHUSDT",
            "S": "BUY",
            "o": "MARKET",
            "X": "FILLED",
            "i": 554433,
            "c": "aegis_ws3_1",
            "z": "0.5",
            "l": "0.5",
            "Z": "1500.0",
            "L": "3000.0",
            "n": "1.5",
            "N": "USDT",
        },
    }
    ev = parse_binance_spot_event(wrapped)
    assert ev is not None
    assert ev.event_type == "ORDER_UPDATE"
    assert ev.symbol == "ETH/USDT"
    assert ev.status == "FILLED"
    assert ev.avg_price == pytest.approx(3000.0)

    cfg = BotConfig(
        testnet_exchange="binance",
        binance_testnet_api_key="bin_key_123",
        binance_testnet_api_secret="bin_sec_123",
        bybit_testnet_api_key="byb_key_456",
        bybit_testnet_api_secret="byb_sec_456",
    )
    assert cfg.effective_testnet_key() == "bin_key_123"
    assert cfg.effective_testnet_secret() == "bin_sec_123"

    cfg.testnet_exchange = "bybit"
    assert cfg.effective_testnet_key() == "byb_key_456"
    assert cfg.effective_testnet_secret() == "byb_sec_456"

