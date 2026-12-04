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


def test_multi_provider_quota_failover_deepseek_and_claude():
    import httpx
    import pytest

    calls: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        auth = request.headers.get("authorization") or request.headers.get("x-api-key") or ""
        calls.append((url, auth))

        if "api.deepseek.com" in url:
            # Simulate DeepSeek depleted balance / 402
            return httpx.Response(402, json={"error": {"message": "Insufficient Balance"}})

        if "api.anthropic.com" in url:
            body = {
                "model": "claude-3-5-haiku-20241022",
                "content": [
                    {
                        "type": "text",
                        "text": json.dumps(
                            {
                                "decision": "APPROVE",
                                "sentiment_score": 0.42,
                                "confidence": 0.84,
                                "size_multiplier": 0.9,
                                "market_regime": "TRENDING_UP",
                                "key_catalysts": ["BTC breakout", "Funding sehat"],
                                "reasoning": "Tren dan likuiditas mendukung entry LONG dengan risiko terukur.",
                            }
                        ),
                    }
                ],
            }
            return httpx.Response(200, json=body)

        return httpx.Response(500, text="unexpected host")

    mock_http = httpx.Client(transport=httpx.MockTransport(handler))
    validator = GeminiTradeValidator(
        api_key="",  # Gemini unconfigured
        deepseek_api_key="sk-deepseek-test-1234567890",
        anthropic_api_key="sk-ant-test-1234567890",
        provider_order=["gemini", "deepseek", "anthropic"],
        routing_strategy="failover",
        http_client=mock_http,
    )
    assert validator.is_live_enabled is True
    tech = {"close": 92000.0, "ema_21": 91500.0, "ema_50": 90000.0, "rsi_14": 58.0, "adx_14": 28.0, "atr_pct": 1.6}

    env = validator.validate_signal("BTC/USDT", "1h", "BUY", 0.67, tech, [])
    assert env.source == "ANTHROPIC_LIVE"
    assert env.model_used.startswith("anthropic/")
    assert env.result.decision == "APPROVE"
    assert len(calls) == 2  # Tried DeepSeek (402) -> immediately failed over to Anthropic (200)

    status = validator.get_providers_status()
    prov_map = {p["provider"]: p for p in status["providers"]}
    assert prov_map["deepseek"]["status"] == "COOLDOWN"
    assert prov_map["deepseek"]["cooldown_remaining_sec"] >= 800  # 15m hard quota cooldown
    assert prov_map["anthropic"]["status"] == "READY"
    assert prov_map["anthropic"]["success_count"] == 1

    # Next symbol skips DeepSeek while on cooldown and goes straight to Anthropic
    env2 = validator.validate_signal("ETH/USDT", "1h", "BUY", 0.66, tech, [])
    assert env2.source == "ANTHROPIC_LIVE"
    assert len(calls) == 3

    # Verify SSRF protection on custom OpenAI base URL
    with pytest.raises(ValueError):
        GeminiTradeValidator(openai_api_key="sk-test", openai_base_url="http://169.254.169.254/latest")


def test_multi_key_rotation_and_reasoning_think_tag_stripping():
    import httpx

    seen_auths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        auth = request.headers.get("authorization", "")
        seen_auths.append(auth)
        if "gsk_first_quota_hit" in auth:
            return httpx.Response(429, json={"error": {"message": "Rate limit reached"}})
        # Simulate DeepSeek-R1 style <think> output wrapped in markdown fence
        think_text = (
            "<think>Evaluating RSI and funding rate carefully...</think>\n"
            "```json\n"
            '{"decision":"REDUCE_SIZE","sentiment_score":0.1,"confidence":0.72,'
            '"size_multiplier":0.5,"market_regime":"RANGING",'
            '"key_catalysts":["Funding netral"],"reasoning":"Porsi dikurangi karena pasar sideways."}\n'
            "```"
        )
        return httpx.Response(
            200,
            json={"model": "deepseek-r1-distill-llama-70b", "choices": [{"message": {"content": think_text}}]},
        )

    mock_http = httpx.Client(transport=httpx.MockTransport(handler))
    validator = GeminiTradeValidator(
        groq_api_key="gsk_first_quota_hit_12345,gsk_second_healthy_67890",
        groq_model="deepseek-r1-distill-llama-70b",
        provider_order=["groq"],
        http_client=mock_http,
    )
    env = validator.validate_signal("SOL/USDT", "1h", "BUY", 0.61, {"close": 180.0}, [])
    assert env.source == "GROQ_LIVE"
    assert env.result.decision == "REDUCE_SIZE"
    assert env.result.size_multiplier == 0.5
    assert len(seen_auths) == 2

