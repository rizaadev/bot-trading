"""Integration tests for FastAPI dashboard and trading control endpoints."""

from __future__ import annotations

from fastapi.testclient import TestClient

from bot.api.server import create_app
from bot.config import BotConfig


def _make_client(tmp_path) -> TestClient:
    cfg = BotConfig(
        data_dir=tmp_path / "data",
        watchlist="BTC/USDT,ETH/USDT",
        timeframe="1h",
        history_bars=320,
        initial_capital=10000.0,
    )
    app = create_app(config=cfg, offline_mode=True)
    return TestClient(app)


def test_api_end_to_end_flow(tmp_path):
    with _make_client(tmp_path) as client:
        # Dashboard HTML served
        r_home = client.get("/")
        assert r_home.status_code == 200
        assert "Octaviq Quant Terminal" in r_home.text

        # Health & status
        assert client.get("/api/health").json()["status"] == "ok"
        status = client.get("/api/status").json()
        assert status["mode"] == "PAPER_TRADING"
        assert status["equity"] == 10000.0

        # Market chart data
        mkt = client.get("/api/market", params={"symbol": "BTC/USDT", "timeframe": "1h", "limit": 200}).json()
        assert len(mkt["candles"]) == 200
        assert len(mkt["ema21"]) > 0
        assert "rsi_14" in mkt["technicals"]

        # Train LightGBM model
        tr = client.post("/api/ml/train", json={"symbol": "BTC/USDT", "timeframe": "1h", "bars": 350})
        assert tr.status_code == 200
        assert "oos_roc_auc" in tr.json()["metrics"]
        assert len(client.get("/api/models").json()["models"]) >= 1

        # Walk-forward backtest
        bt = client.post(
            "/api/backtest/run",
            json={"symbol": "BTC/USDT", "timeframe": "1h", "bars": 350, "initial_capital": 10000.0},
        )
        assert bt.status_code == 200
        bt_data = bt.json()
        assert bt_data["oos_bars"] > 50
        assert len(bt_data["equity_curve"]) == bt_data["oos_bars"]

        # On-demand AI analysis & cycle-now
        ana = client.post("/api/ai/analyze", json={"symbol": "BTC/USDT"})
        assert ana.status_code == 200
        assert ana.json()["validation"]["decision"] in ("APPROVE", "REDUCE_SIZE", "VETO")

        cyc = client.post("/api/bot/cycle-now", json={"symbols": ["BTC/USDT"]})
        assert cyc.status_code == 200
        assert len(client.get("/api/ai-logs").json()["logs"]) >= 1

        # Kill-switch toggle
        ks = client.post("/api/bot/kill-switch", json={"enabled": True}).json()
        assert ks["kill_switch"] is True
        assert ks["summary"]["circuit_breaker_ok"] is False

        # Settings update (does not leak raw API keys, tokens, or webhook URLs)
        upd = client.put(
            "/api/settings",
            json={
                "gemini_api_key": "AIzaSyFakeSecretKey123456",
                "gemini_model": "gemini-3.5-flash-lite",
                "risk_per_trade_pct": 0.02,
                "enable_derivatives_features": True,
                "enable_ensemble_xgb": True,
                "enable_regime_switching": True,
                "telegram_bot_token": "99999:SuperSecretBotToken",
                "telegram_chat_id": "123456789",
                "discord_webhook_url": "https://discord.com/api/webhooks/111/SuperSecretHook",
                "testnet_api_key": "TestnetKeySecret999",
                "testnet_api_secret": "TestnetSecretValue999",
            },
        ).json()
        assert upd["gemini_configured"] is True
        assert upd["telegram_configured"] is True
        assert upd["discord_configured"] is True
        assert upd["testnet_configured"] is True
        for leaked in ("FakeSecretKey", "SuperSecretBotToken", "SuperSecretHook", "TestnetSecretValue999"):
            assert leaked not in str(upd)
        assert upd["gemini_model"] == "gemini-3.5-flash-lite"

        # v2 endpoints: derivatives, drift monitor, retrain-all, testnet status
        deriv = client.get("/api/derivatives", params={"symbol": "BTC/USDT"})
        assert deriv.status_code == 200
        assert "fear_greed_value" in deriv.json()

        drift = client.get("/api/ml/drift")
        assert drift.status_code == 200
        assert len(drift.json()["symbols"]) >= 1

        retrain = client.post("/api/ml/retrain-all")
        assert retrain.status_code == 200
        assert len(retrain.json()["retrained"]) >= 1

        # v3 endpoints: portfolio backtest, walk-forward optimizer, analytics, CSV/Markdown exports
        pf = client.post(
            "/api/quant/portfolio-backtest",
            json={"symbols": ["BTC/USDT", "ETH/USDT"], "timeframe": "1h", "bars": 320, "initial_capital": 10000.0},
        )
        assert pf.status_code == 200
        assert pf.json()["oos_bars"] >= 50
        assert len(pf.json()["per_asset"]) == 2

        opt = client.post(
            "/api/quant/optimize",
            json={"symbol": "BTC/USDT", "timeframe": "1h", "bars": 350, "initial_capital": 10000.0},
        )
        assert opt.status_code == 200
        assert opt.json()["combinations_tested"] == 36
        assert "holdout_metrics" in opt.json()

        ana_ov = client.get("/api/analytics/overview")
        assert ana_ov.status_code == 200
        assert "veto_scorecard" in ana_ov.json()
        assert "trade_analytics" in ana_ov.json()

        for path, mime_part in (
            ("/api/export/trades.csv", "text/csv"),
            ("/api/export/ai-logs.csv", "text/csv"),
            ("/api/export/equity.csv", "text/csv"),
            ("/api/export/journal.md", "text/markdown"),
        ):
            exp = client.get(path)
            assert exp.status_code == 200
            assert mime_part in exp.headers.get("content-type", "")
            assert len(exp.text) > 10

        # Reset paper account
        rst = client.post("/api/bot/reset", json={"initial_capital": 25000.0}).json()
        assert rst["summary"]["equity"] == 25000.0
        assert rst["summary"]["kill_switch"] is False
