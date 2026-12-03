"""Tests for Gemini 4 Interactions API validator, structured schema, caching, and fallback."""

from __future__ import annotations

import json
from types import SimpleNamespace

from bot.ai.gemini_validator import GeminiTradeValidator, TradeValidationResult
from bot.data.news_feed import NewsItem


class FakeInteractionsAPI:
    def __init__(self, payload: dict) -> None:
        self.payload = payload
        self.calls: list[dict] = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(output_text=json.dumps(self.payload))


class FakeGenAIClient:
    def __init__(self, payload: dict) -> None:
        self.interactions = FakeInteractionsAPI(payload)


def test_gemini_interactions_api_call_and_caching():
    mock_payload = {
        "decision": "REDUCE_SIZE",
        "sentiment_score": 0.25,
        "confidence": 0.78,
        "size_multiplier": 0.5,
        "market_regime": "TRENDING_UP",
        "key_catalysts": ["ETF inflow positif", "Volatilitas CPI"],
        "reasoning": "Tren naik masih sehat namun ada risiko volatilitas makro jangka pendek.",
    }
    fake_client = FakeGenAIClient(mock_payload)
    validator = GeminiTradeValidator(
        api_key="test-key",
        model_name="gemini-4-hydrogen",
        enable_google_search=True,
        cooldown_sec=600,
        client=fake_client,
    )
    tech = {"close": 68000.0, "ema_21": 67500.0, "ema_50": 66000.0, "rsi_14": 61.0, "adx_14": 26.0, "atr_pct": 1.8}

    env1 = validator.validate_signal("BTC/USDT", "1h", "BUY", 0.68, tech, [])
    assert env1.source == "GEMINI_LIVE"
    assert env1.model_used == "gemini-4-hydrogen"
    assert env1.result.decision == "REDUCE_SIZE"
    assert env1.result.size_multiplier == 0.5
    assert len(fake_client.interactions.calls) == 1

    # Verify Interactions API modern structured output & tool format
    call_kwargs = fake_client.interactions.calls[0]
    assert call_kwargs["model"] == "gemini-4-hydrogen"
    assert call_kwargs["response_format"]["type"] == "text"
    assert call_kwargs["response_format"]["mime_type"] == "application/json"
    assert "properties" in call_kwargs["response_format"]["schema"]
    assert call_kwargs["tools"] == [{"type": "google_search"}]
    assert call_kwargs["store"] is False

    # Second call within cooldown returns cached result without calling API again
    env2 = validator.validate_signal("BTC/USDT", "1h", "BUY", 0.69, tech, [])
    assert env2.cached is True
    assert env2.source == "GEMINI_CACHED"
    assert len(fake_client.interactions.calls) == 1


def test_gemini_veto_forces_zero_multiplier():
    mock_payload = {
        "decision": "VETO",
        "sentiment_score": -0.85,
        "confidence": 0.91,
        "size_multiplier": 0.8,  # validator must clamp VETO to 0.0
        "market_regime": "HIGH_VOLATILITY_NEWS",
        "key_catalysts": ["Major exchange hack"],
        "reasoning": "Berita peretasan besar memicu risiko likuidasi tinggi.",
    }
    validator = GeminiTradeValidator(client=FakeGenAIClient(mock_payload))
    env = validator.validate_signal("ETH/USDT", "1h", "BUY", 0.65, {"close": 3200.0}, [])
    assert env.result.decision == "VETO"
    assert env.result.size_multiplier == 0.0


def test_offline_heuristic_fallback_without_api_key():
    validator = GeminiTradeValidator(api_key="", model_name="gemini-4-hydrogen")
    assert validator.is_live_enabled is False

    bearish_news = [
        NewsItem(title="Major DeFi bridge exploit triggers massive liquidation", source="CoinDesk"),
        NewsItem(title="SEC lawsuit causes market crash fears", source="Cointelegraph"),
    ]
    env = validator.validate_signal(
        symbol="SOL/USDT",
        timeframe="1h",
        ml_signal="BUY",
        ml_prob_up=0.63,
        technicals={"close": 150.0, "rsi_14": 62.0, "adx_14": 25.0, "atr_pct": 2.0, "ema_21": 151.0, "ema_50": 148.0},
        news_items=bearish_news,
    )
    assert env.source == "OFFLINE_FALLBACK"
    assert isinstance(env.result, TradeValidationResult)
    assert env.result.decision == "VETO"
    assert env.result.size_multiplier == 0.0
